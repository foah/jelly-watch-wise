import json
from abc import abstractmethod

import requests

from misc import get_hours_of_today, normalize_user_id, build_auth_headers


class StatsUnavailableError(Exception):
    pass


class AggregatedStatsSource:
    @abstractmethod
    def get_total_time_sec(self, user_id, date_start, date_end):
        pass


class PlaytimeReporting(AggregatedStatsSource):
    def __init__(self, server, token):
        self.server = server.rstrip('/')
        self.token = token
        self.headers = build_auth_headers(self.token)
        self.decoder = json.JSONDecoder()

    def get_total_time_sec(self, user_id, date_start, date_end):
        # Playback Reporting stores user ids without dashes ("N" format), while Jellyfin may return
        # them with dashes: compare both sides without dashes, so an update cannot reset the counter.
        uid = normalize_user_id(user_id)
        sql = f"SELECT SUM(PlayDuration) AS TotalTime FROM PlaybackActivity" \
              f" WHERE REPLACE(LOWER(UserId), '-', '') = '{uid}'" \
              f" AND DateCreated > '{date_start}' AND DateCreated < '{date_end}'"
        payload = {'CustomQueryString': sql}
        try:
            r = requests.post(f"{self.server}/user_usage_stats/submit_custom_query", headers=self.headers,
                              data=json.dumps(payload), timeout=15)
        except requests.RequestException as e:
            raise StatsUnavailableError(f'Playback Reporting request failed: {e}') from e
        if r.status_code != 200:
            raise StatsUnavailableError(f'Playback Reporting returned HTTP {r.status_code}: {r.text[:300]}')
        try:
            data = self.decoder.decode(r.text)
            results = data.get('results') or []
            message = str(data.get('message') or '')
        except (ValueError, AttributeError) as e:
            raise StatsUnavailableError(f'Playback Reporting returned an unreadable answer: {r.text[:300]}') from e
        if not results:
            # the plugin answers an SQL error with an error message and no rows: that is not 0 minutes
            if message.startswith('Query executed, no data returned'):
                return 0
            raise StatsUnavailableError(f'Playback Reporting query failed: {message[:300]}')
        try:
            result_text = results[0][0]
            return int(float(result_text)) if result_text not in (None, '') else 0
        except (TypeError, ValueError, IndexError, KeyError) as e:
            raise StatsUnavailableError(f'Playback Reporting returned an unexpected value: {r.text[:300]}') from e


class JellyStats(AggregatedStatsSource):
    def __init__(self, server, token):
        self.server = server.rstrip('/')
        self.token = token
        self.headers = {'accept': 'application/json',
                        'content-Type': 'application/json',
                        'x-api-token': f'{self.token}'}
        self.decoder = json.JSONDecoder()

    def get_total_time_sec(self, user_id, date_start, date_end):
        hours = get_hours_of_today()
        payload = {
            'hours': f'{hours}',
            'userid': f'{user_id}'
        }
        try:
            r = requests.post(f"{self.server}/stats/getGlobalUserStats", headers=self.headers,
                              data=json.dumps(payload), timeout=10)
        except requests.RequestException as e:
            raise StatsUnavailableError(f'JellyStat request failed: {e}') from e
        if r.status_code != 200:
            raise StatsUnavailableError(f'JellyStat returned HTTP {r.status_code}')
        if not r.text:  # version 1.1.1 returns inconsistent results - empty string instead of reporting 0 plays
            return 0
        try:
            result_text = self.decoder.decode(r.text)["total_playback_duration"]
            return int(float(result_text)) if result_text else 0
        except (ValueError, TypeError, KeyError) as e:
            raise StatsUnavailableError(f'JellyStat returned an unexpected answer: {r.text[:300]}') from e
