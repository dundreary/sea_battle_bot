import base64
import os
import unittest
from unittest.mock import patch

os.environ.setdefault('BOT_TOKEN', 'test-token')

import api
from backgammon import BackgammonGame

AUDIO = base64.b64encode(b'\x1aE\xdf\xa3' + b'0' * 2000).decode()


def live_game(code='VOX1'):
    g = BackgammonGame(code, 1, 2)
    g.phase = 'playing'
    api.bg_games[code] = g
    return g


class VoiceMessageTests(unittest.TestCase):
    def setUp(self):
        self.patches = [patch.object(api, 'save'), patch.object(api, '_notify_recipient', return_value=[])]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        for code in ('VOX1', 'VOX2', 'VOX3', 'VOX4'):
            api.bg_games.pop(code, None)

    def send(self, uid=1, code='VOX1', **over):
        data = {'game': 'backgammon', 'mime': 'audio/webm;codecs=opus', 'duration': 4.2, 'audio': AUDIO}
        data.update(over)
        return api._handle_voice_opponent(data, uid, code)

    def test_delivered_once_to_opponent_and_not_persisted(self):
        g = live_game()
        with patch.object(api, '_message_monotonic_clock', return_value=10):
            res = self.send()
        self.assertEqual(res[0], {'ok': True})
        # Sender does not get their own recording.
        self.assertEqual(api._handle_bg_state({}, 1, 'VOX1')['state']['voice'], [])
        got = api._handle_bg_state({}, 2, 'VOX1')['state']['voice']
        self.assertEqual(got, [{'mime': 'audio/webm', 'duration': 4.2, 'audio': AUDIO}])
        self.assertEqual(api._handle_bg_state({}, 2, 'VOX1')['state']['voice'], [])
        with patch.object(api, '_message_monotonic_clock', return_value=20):
            self.send()
        self.assertNotIn('_voice_inbox', g.to_dict())
        self.assertNotIn(AUDIO, repr(g.to_dict()))

    def test_rejects_bad_input(self):
        live_game()
        with patch.object(api, '_message_monotonic_clock', return_value=10):
            self.assertEqual(self.send(mime='video/mp4')['error'], 'invalid_voice')
            self.assertEqual(self.send(mime=None)['error'], 'invalid_voice')
            self.assertEqual(self.send(duration=45)['error'], 'invalid_voice')
            self.assertEqual(self.send(duration='3')['error'], 'invalid_voice')
            self.assertEqual(self.send(duration=True)['error'], 'invalid_voice')
            self.assertEqual(self.send(audio='not base64!!')['error'], 'invalid_voice')
            self.assertEqual(self.send(audio='')['error'], 'voice_too_large')
            big = base64.b64encode(b'0' * (api.VOICE_MAX_BYTES + 1)).decode()
            self.assertEqual(self.send(audio=big)['error'], 'voice_too_large')
            self.assertEqual(self.send(game='checkers')['error'], 'unknown_game')
            self.assertEqual(self.send(uid=3)['error'], 'not_in_game')

    def test_unavailable_outside_live_multiplayer(self):
        solo = BackgammonGame('VOX2', 1, solo=True)
        solo.player2_id = 0
        solo.phase = 'playing'
        api.bg_games['VOX2'] = solo
        g = live_game('VOX3')
        g.phase = 'finished'
        with patch.object(api, '_message_monotonic_clock', return_value=10):
            self.assertEqual(self.send(code='VOX2')['error'], 'message_unavailable')
            self.assertEqual(self.send(code='VOX3')['error'], 'message_unavailable')

    def test_rate_limit_and_queue_cap(self):
        live_game('VOX4')
        times = iter([10, 11, 14, 18, 22, 26, 30])
        with patch.object(api, '_message_monotonic_clock', side_effect=lambda: next(times)):
            self.assertTrue(self.send(code='VOX4')[0]['ok'])
            self.assertEqual(self.send(code='VOX4')['error'], 'message_rate_limited')
            for _ in range(4):
                self.assertTrue(self.send(code='VOX4')[0]['ok'])
            self.assertEqual(self.send(code='VOX4')['error'], 'message_queue_full')

    def test_route_is_registered_with_notifications(self):
        self.assertIs(api._HANDLERS['/api/voice_opponent'], api._handle_voice_opponent)
        self.assertIn('/api/voice_opponent', api.NOTIFY_PATHS)


if __name__ == '__main__':
    unittest.main()


class DurakChatTests(unittest.TestCase):
    """Text and voice messages in a Durak game with a friend."""

    def setUp(self):
        from durak import DurakGame
        self.patches = [patch.object(api, 'save'), patch.object(api, '_notify_recipient', return_value=[])]
        for p in self.patches:
            p.start()
        g = DurakGame('DKVOX', 1, 2)
        g.start(1)
        api.durak_games['DKVOX'] = g
        self.game = g

    def tearDown(self):
        for p in self.patches:
            p.stop()
        api.durak_games.pop('DKVOX', None)

    def test_voice_and_text_reach_opponent_during_play(self):
        with patch.object(api, '_message_monotonic_clock', return_value=10):
            res = api._handle_voice_opponent(
                {'game': 'durak', 'mime': 'audio/mp4', 'duration': 3.0, 'audio': AUDIO}, 1, 'DKVOX')
        self.assertEqual(res[0], {'ok': True})
        with patch.object(api, '_message_monotonic_clock', return_value=10):
            res = api._handle_message_opponent({'game': 'durak', 'message': 'привет'}, 1, 'DKVOX')
        self.assertEqual(res[0], {'ok': True})
        self.assertEqual(api._handle_durak_state({}, 1, 'DKVOX')['state']['voice'], [])
        state = api._handle_durak_state({}, 2, 'DKVOX')['state']
        self.assertEqual(state['voice'], [{'mime': 'audio/mp4', 'duration': 3.0, 'audio': AUDIO}])
        self.assertEqual(state['messages'], ['привет'])
        self.assertEqual(api._handle_durak_state({}, 2, 'DKVOX')['state']['voice'], [])

    def test_voice_unavailable_when_finished_or_solo(self):
        self.game.phase = 'finished'
        res = api._handle_voice_opponent(
            {'game': 'durak', 'mime': 'audio/mp4', 'duration': 3.0, 'audio': AUDIO}, 1, 'DKVOX')
        self.assertEqual(res['error'], 'message_unavailable')
