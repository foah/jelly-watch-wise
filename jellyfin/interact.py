import os.path
from datetime import datetime, timedelta

import i18n
import yaml

from config import logger
from jellyfin.api import ServerApi, JellyfinApiError
from jellyfin.stats import PlaytimeReporting, JellyStats, StatsUnavailableError
from misc import clip


class FoldersBackup:
    def __init__(self, folder_backup_name='config/user-folders.bck'):
        self.folder_backup_name = folder_backup_name

    def _load(self):
        if not os.path.isfile(self.folder_backup_name):
            return {}
        try:
            with open(self.folder_backup_name, 'r') as file:
                backup = yaml.safe_load(file)
        except (OSError, yaml.YAMLError) as e:
            backup = e
        if isinstance(backup, dict):
            return backup
        # an empty or unreadable backup must not stop the service: set it aside and start a new one
        corrupt_name = f'{self.folder_backup_name}.corrupt-{datetime.now():%Y%m%d-%H%M%S}'
        logger.error(f'folders backup {self.folder_backup_name} is empty or unreadable ({backup!r}), '
                     f'moved to {corrupt_name}; folders of locked users may have to be restored by hand')
        os.replace(self.folder_backup_name, corrupt_name)
        return {}

    def _save(self, backup):
        # write a temporary file, then rename it: a crash or a container stop while writing
        # can no longer leave a truncated backup behind
        tmp_name = f'{self.folder_backup_name}.tmp'
        with open(tmp_name, 'w') as file:
            yaml.dump(backup, file)
            file.flush()
            os.fsync(file.fileno())
        os.replace(tmp_name, self.folder_backup_name)

    def keep_user_folders(self, user_id, folders):
        count = len(folders)
        logger.debug(f'keep folders of user {user_id}, total {count}')
        if count > 0:
            folders_collection = self._load()
            if folders_collection.get(user_id) == folders:
                return  # unchanged: no need to rewrite the file at every poll
            folders_collection[user_id] = folders
            self._save(folders_collection)

    def restore_user_folders(self, user_id):
        logger.debug(f'restore user folders {user_id}')
        return self._load().get(user_id, [])


class ServerInteraction:
    def __init__(self, config):
        self.config = config
        self.backup = FoldersBackup()
        if config.stats_host:
            stats = JellyStats(config.stats_host, config.stats_token)
        else:
            stats = PlaytimeReporting(config.host, config.token)
        self.api = ServerApi(config.host, config.token, stats)
        self.select_users = config.get_select_users(self.api.get_users())
        self.user_data = self.get_user_data()

    def get_user_data(self):
        user_data = {}
        for user_id in self.select_users:
            limit = self.config.get_limit(user_id)
            folders = self.api.get_enabled_folders(user_id)
            if not self.are_only_unlimited_folders(folders):
                self.backup.keep_user_folders(user_id, folders)
            user_data[user_id] = {'folders': folders, 'altered_limit': limit}
        return user_data

    def are_only_unlimited_folders(self, folders):
        return len(folders) == 0 or all(x in self.config.no_limit_folders for x in folders)

    def keep_unlimited_folders(self, folders):
        return [x for x in folders if x in self.config.no_limit_folders]

    def media_folders_locker(self, user_id):
        logger.debug('media folders lock/unlock')
        try:
            self._media_folders_locker(user_id)
        except StatsUnavailableError as e:
            # fail closed: without a reliable watch time, keep the current lock state
            logger.error(f'watch time unknown, lock state unchanged: {e}')
        except JellyfinApiError as e:
            logger.error(f'Jellyfin API error, lock state unchanged: {e}')

    def _media_folders_locker(self, user_id):
        time = self.get_today_watched_min(user_id)
        time_left = self.user_data[user_id]['altered_limit'] - time
        folders = self.api.get_enabled_folders(user_id)
        if not self.are_only_unlimited_folders(folders):
            self.backup.keep_user_folders(user_id, folders)
        if time_left > 0:
            prev_folders = self.user_data[user_id]['folders']
            if self.are_only_unlimited_folders(prev_folders):
                prev_folders = self.backup.restore_user_folders(user_id)
            if len(prev_folders) > 0 and len(prev_folders) > len(folders):
                self.api.set_enabled_folders(user_id, prev_folders)
                logger.info('folders restored')
        else:
            if not self.are_only_unlimited_folders(folders):
                self.user_data[user_id]['folders'] = folders  # store all folders for later restore
                kept_folders = self.keep_unlimited_folders(folders)
                self.api.set_enabled_folders(user_id, kept_folders)
                logger.info('folders disabled - soft lock action')

    def get_today_watched_min(self, user_id):
        now = datetime.today()
        date_start = now.strftime('%Y-%m-%d')
        date_end = (now + timedelta(1)).strftime('%Y-%m-%d')
        # date_start = '2024-11-09'
        # date_end = '2024-11-10'
        time = self.api.get_total_time_sec(user_id, date_start, date_end) // 60
        return time

    def disable_user(self, user_id, is_disabled: bool = False):
        self.api.disable_user(user_id, is_disabled)

    def reset_altered_limits(self):
        for user_id in self.select_users:
            self.user_data[user_id]['altered_limit'] = self.config.get_limit(user_id)

    def alter_limit(self, user_id, diff):
        current_limit = self.user_data[user_id]['altered_limit']
        self.user_data[user_id]['altered_limit'] = clip(current_limit + diff, 0, 360)

    def get_altered_limit(self, user_id):
        return self.user_data[user_id]['altered_limit']

    def enable_accounts(self):
        if self.config.account_enable_on_day_reset:
            for user_id in self.select_users:
                try:
                    self.disable_user(user_id, False)
                except JellyfinApiError as e:
                    logger.error(f'could not enable account {user_id}: {e}')

    def refresh_view(self, view, user_id):
        logger.debug('refresh_view started for {}'.format(self.select_users[user_id]))
        try:
            is_disabled = self.api.is_user_disabled(user_id)
            time_watched = self.get_today_watched_min(user_id)
        except (StatsUnavailableError, JellyfinApiError) as e:
            logger.error(f'view not refreshed: {e}')
            return
        altered_limit = self.get_altered_limit(user_id)
        default_limit = self.config.get_limit(user_id)
        time_left = altered_limit - time_watched
        folders = self.user_data[user_id]['folders']

        if view['user_id'] != user_id:
            view['user_id'] = user_id
            view['user_link'] = f'{self.config.host}/web/#/dashboard/users/access?userId={user_id}'
            logger.debug('user changed for {}, limit: {}'.format(self.select_users[user_id], altered_limit))
        view['time_left'] = time_left
        view['time_watched_msg'] = i18n.t('watched', t=time_watched)
        view['time_left_msg'] = i18n.t('left', t=time_left) if time_left > 0 else i18n.t('exceed', t=-time_left)
        view['default_limit_msg'] = i18n.t('default', t=default_limit)
        view['altered_limit_msg'] = i18n.t('today', t=altered_limit)
        view['active_msg'] = i18n.t('disabled') if is_disabled else i18n.t('enabled')
        view['progress'] = (time_watched / altered_limit) if altered_limit else 1.0
        view['folders'] = "Folders:\n" + " \n".join(folders)
