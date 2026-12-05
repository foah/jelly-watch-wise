import json

import requests

from jellyfin.stats import AggregatedStatsSource
from misc import build_auth_headers


class JellyfinApiError(Exception):
    """The Jellyfin server did not answer as expected: callers must keep the current lock state."""
    pass


class ServerApi:
    def __init__(self, server, token, stats: AggregatedStatsSource):
        self.server = server.rstrip('/')
        self.token = token
        self.headers = build_auth_headers(self.token)
        self.decoder = json.JSONDecoder()
        self.stats = stats

    def _request(self, method, path, expected_status, **kwargs):
        try:
            r = requests.request(method, f'{self.server}{path}', headers=self.headers, timeout=15, **kwargs)
        except requests.RequestException as e:
            raise JellyfinApiError(f'{method} {path} failed: {e}') from e
        if r.status_code != expected_status:
            raise JellyfinApiError(f'{method} {path} returned HTTP {r.status_code}: {r.text[:300]}')
        return r

    def _decode(self, r, path):
        try:
            return self.decoder.decode(r.text)
        except ValueError as e:
            raise JellyfinApiError(f'GET {path} returned invalid JSON: {e}') from e

    def get_users(self):
        path = '/Users'
        users = self._decode(self._request('GET', path, 200), path)
        try:
            return {x["Id"]: x["Name"] for x in users}
        except (TypeError, KeyError) as e:
            raise JellyfinApiError(f'GET {path} returned an unexpected answer: {e}') from e

    def get_total_time_sec(self, user_id, date_start, date_end):
        return self.stats.get_total_time_sec(user_id, date_start, date_end)

    def get_user_policy(self, user_id):
        path = f'/Users/{user_id}'
        user = self._decode(self._request('GET', path, 200), path)
        try:
            return user["Policy"]
        except (TypeError, KeyError) as e:
            raise JellyfinApiError(f'GET {path} returned no policy: {e}') from e

    def set_user_policy(self, user_id, policy):
        self._request('POST', f'/Users/{user_id}/Policy', 204, data=json.dumps(policy))

    def disable_user(self, user_id, is_disabled: bool):
        policy = self.get_user_policy(user_id)
        policy["IsDisabled"] = is_disabled
        self.set_user_policy(user_id, policy)

    def is_user_disabled(self, user_id):
        return self.get_user_policy(user_id)["IsDisabled"]

    def get_enabled_folders(self, user_id):
        return self.get_user_policy(user_id)["EnabledFolders"]

    def set_enabled_folders(self, user_id, folders):
        policy = self.get_user_policy(user_id)
        policy["EnabledFolders"] = folders
        self.set_user_policy(user_id, policy)
