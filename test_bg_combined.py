import unittest
from backgammon import BackgammonGame, WHITE, BLACK

class CombinedMoves(unittest.TestCase):
 def game(self, point, dice, variant='short'):
  g=BackgammonGame('ABCDEF',1,2,variant=variant); g.board=[0]*24; g.head_black=0; g.board[point]=1; g.turn=WHITE; g.dice=dice; return g
 def test_move_and_dice(self):
  for variant,src,dst in [('short',10,15),('long',20,15)]:
   with self.subTest(variant=variant):
    g=self.game(src,[4,1],variant); self.assertIn([src,dst],[m for seq in g.get_state(1)['legal_moves'] for m in seq]); self.assertIsNotNone(g.move(1,src,dst)); self.assertEqual(g.board[dst],1); self.assertEqual(g.board[src],0); self.assertEqual(g.turn,-1)
 def test_bear_off_by_two_dice(self):
  g=self.game(19,[4,1]); self.assertIn([19,-1],[m for seq in g.get_state(1)['legal_moves'] for m in seq]); self.assertIsNotNone(g.move(1,19,-1)); self.assertEqual(g.off[0],1)
 def test_blocked_intermediate_rejected(self):
  g=self.game(10,[4,1]);g.board[0]=1;g.board[11]=-2;g.board[14]=-2
  self.assertNotIn([10,15],[m for seq in g.get_state(1)['legal_moves'] for m in seq]);self.assertIsNone(g.move(1,10,15));self.assertEqual(g.board[10],1)
 def test_one_open_intermediate(self):
  g=self.game(10,[4,1]);g.board[11]=-2
  self.assertIsNotNone(g.move(1,10,15));self.assertEqual(g.board[15],1)
 def test_double_multiple_steps(self):
  g=self.game(2,[3,3,3,3]);self.assertIsNotNone(g.move(1,2,14));self.assertEqual(g.board[14],1)
 def test_black_bear_off(self):
  for variant,src in [('short',4),('long',16)]:
   with self.subTest(variant=variant):
    g=self.game(src,[4,1],variant);g.board[src]=-1;g.turn=BLACK
    self.assertIn([src,-1],[m for seq in g.get_state(2)['legal_moves'] for m in seq]);self.assertIsNotNone(g.move(2,src,-1));self.assertEqual(g.off[1],1)
class FirstRollUndo(unittest.TestCase):
 def test_opening_roll_cannot_be_rethrown(self):
  from backgammon import BackgammonGame
  g=BackgammonGame('UNDO01',1,2)
  g.first_roll={1:6,2:3}
  g.apply_first_roll(1)
  self.assertFalse(g.get_state(1)['can_undo_first_roll'])
  self.assertIsNone(g.undo_first_roll(1))
  self.assertEqual(g.phase,'playing')
  self.assertEqual(g.first_roll,{1:6,2:3})

class UndoMove(unittest.TestCase):
 def test_undo_last_move(self):
  g=BackgammonGame('UNDO02',1,2)
  g.board=[0]*24; g.head_black=0; g.board[10]=1; g.turn=WHITE; g.dice=[4,4]; g.used_dice=0
  before=list(g.board)
  self.assertIsNotNone(g.move(1,10,14))
  self.assertNotEqual(g.board,before)
  self.assertTrue(g.get_state(1)['can_undo_move'])
  g.undo_move(1)
  self.assertEqual(g.board,before)
  self.assertFalse(g.get_state(1)['can_undo_move'])
  self.assertIsNone(g.undo_move(1))

class UndoSeveralMoves(unittest.TestCase):
 def test_undo_steps_back_one_move_at_a_time(self):
  g=BackgammonGame('UNDO04',1,2)
  g.board=[0]*24; g.head_black=0; g.board[10]=1; g.turn=WHITE; g.dice=[4,4,4,4]; g.used_dice=0
  start=list(g.board)
  self.assertIsNotNone(g.move(1,10,14)); after1=list(g.board)
  self.assertIsNotNone(g.move(1,14,18)); after2=list(g.board)
  self.assertIsNotNone(g.move(1,18,22)); after3=list(g.board)
  self.assertEqual(g.get_state(1)['undo_depth'],3)
  g.undo_move(1); self.assertEqual(g.board,after2); self.assertEqual(g.used_dice,2)
  self.assertEqual(g.get_state(1)['undo_depth'],2)
  g.undo_move(1); self.assertEqual(g.board,after1)
  self.assertTrue(g.get_state(1)['can_undo_move'])
  # A new move after undoing starts a fresh chain from the restored board.
  self.assertIsNotNone(g.move(1,14,18)); self.assertEqual(g.get_state(1)['undo_depth'],2)
  g.undo_move(1); g.undo_move(1)
  self.assertEqual(g.board,start); self.assertEqual(g.used_dice,0)
  self.assertFalse(g.get_state(1)['can_undo_move']); self.assertIsNone(g.undo_move(1))
 def test_chain_survives_persistence(self):
  g=BackgammonGame('UNDO05',1,2)
  g.board=[0]*24; g.head_black=0; g.board[10]=1; g.turn=WHITE; g.dice=[4,4,4,4]; g.used_dice=0
  start=list(g.board)
  g.move(1,10,14); g.move(1,14,18)
  r=BackgammonGame.from_dict(g.to_dict())
  r.undo_move(1); r.undo_move(1)
  self.assertEqual(r.board,start)

class UndoAfterTurnSwitch(unittest.TestCase):
 def test_undo_is_cleared_when_turn_changes(self):
  g=BackgammonGame('UNDO03',1,2)
  g.board=[0]*24; g.head_black=0; g.board[10]=1; g.turn=WHITE; g.dice=[4,4,4,4]; g.used_dice=0
  self.assertIsNotNone(g.move(1,10,14))
  self.assertTrue(g.get_state(1)['can_undo_move'])
  # Use all dice -> turn switches, undo must be invalidated.
  self.assertIsNotNone(g.move(1,14,18))
  self.assertIsNotNone(g.move(1,18,22))
  self.assertIsNotNone(g.move(1,22,-1))
  self.assertFalse(g.get_state(1)['can_undo_move'])
  self.assertIsNone(g.undo_move(1))

if __name__=='__main__':unittest.main()
