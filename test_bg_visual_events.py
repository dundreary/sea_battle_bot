import unittest
from unittest.mock import patch
from backgammon import BackgammonGame, BLACK

class VisualEvents(unittest.TestCase):
 def test_roll_move_and_roundtrip(self):
  g=BackgammonGame('ABCDEF',1,2); g.board=[0]*24;g.board[10]=1
  with patch('backgammon.roll_dice',return_value=[4,1]): g.roll(1)
  self.assertTrue(g.move(1,10,15))
  events=g.get_state(2)['visual_events']
  self.assertEqual([e['kind'] for e in events],['roll','move','move'])
  self.assertEqual([e['id'] for e in events],[1,2,3])
  self.assertEqual(events[0]['board'][10],1)
  self.assertEqual(events[-1]['board'][15],1)
  self.assertEqual(BackgammonGame.from_dict(g.to_dict()).visual_events,events)
 def test_bot_roll_and_each_move(self):
  g=BackgammonGame('ABCDEF',1,0,solo=True);g.board=[0]*24;g.board[14]=-1;g.turn=BLACK
  with patch('backgammon.roll_dice',return_value=[4,1]):g.bot_turn()
  events=g.get_state(1)['visual_events']
  self.assertEqual([e['kind'] for e in events],['roll','move','move'])
  self.assertTrue(all(e['actor']==BLACK for e in events))
 def test_history_is_bounded(self):
  g=BackgammonGame('ABCDEF',1,2)
  for _ in range(40):g._record_visual_event('roll')
  self.assertEqual(len(g.visual_events),32);self.assertEqual(g.visual_events[-1]['id'],40)
 def test_state_only_sends_recent_animation_events(self):
  g=BackgammonGame('ABCDEF',1,2)
  for _ in range(20):g._record_visual_event('roll')
  st=g.get_state(2)
  self.assertEqual(st['visual_seq'],20)
  self.assertEqual([e['id'] for e in st['visual_events']],[15,16,17,18,19,20])
  self.assertEqual(len(g.to_dict()['visual_events']),20)
if __name__=='__main__':unittest.main()
