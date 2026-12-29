import unittest
from forecast_engine import predict,maintenance_windows,in_maintenance,conditional
P={'id':1,'min_min':120,'max_min':180}
def e(kind,at,i=1):return {'id':i,'place_id':1,'kind':kind,'at':at}
class ForecastTests(unittest.TestCase):
 def test_uniform(self):
  self.assertEqual(predict(P,[e('kill','2026-12-28T12:00:00')], '2026-12-28T14:30:00')['prob'],50)
 def test_fixed(self):
  q={'id':1,'min_min':120,'max_min':120}
  self.assertEqual(predict(q,[e('kill','2026-12-28T12:00:00')], '2026-12-28T13:59:00')['prob'],0)
  self.assertEqual(predict(q,[e('kill','2026-12-28T12:00:00')], '2026-12-28T14:00:00')['prob'],100)
 def test_absence(self):
  events=[e('kill','2026-12-28T12:00:00'),e('absent','2026-12-28T14:30:00',2)]
  self.assertEqual(predict(P,events,'2026-12-28T14:45:00')['prob'],50)
 def test_midpoint_inferred(self):
  events=[e('kill','2026-12-28T12:00:00'),e('absent','2026-12-28T15:30:00',2)]
  result=predict(P,events,'2026-12-28T17:00:00')
  self.assertTrue(result['inferred']);self.assertEqual(result['earliest'][:16],'2026-12-28T16:30')
 def test_seen_absent(self):
  events=[e('kill','2026-12-28T12:00:00'),e('seen','2026-12-28T14:40:00',2),e('absent','2026-12-28T14:50:00',3)]
  self.assertEqual(predict(P,events,'2026-12-28T15:00:00')['earliest'][:16],'2026-12-28T16:45')
 def test_repeated_unknown(self):
  events=[e('kill','2026-12-28T12:00:00'),e('absent','2026-12-28T15:30:00',2),e('absent','2026-12-28T19:40:00',3)]
  self.assertIsNone(predict(P,events,'2026-12-28T20:00:00')['prob'])
 def test_maintenance_timer_runs(self):
  events=[e('kill','2026-12-29T09:00:00')]
  self.assertEqual(predict(P,events,'2026-12-29T15:00:00')['prob'],100)
  self.assertTrue(in_maintenance('2026-12-29T12:00:00'))
  self.assertFalse(in_maintenance('2026-12-29T15:00:00'))
 def test_maintenance_long(self):
  q={'id':1,'min_min':60,'max_min':780}
  self.assertAlmostEqual(predict(q,[e('kill','2026-12-29T09:00:00')],'2026-12-29T15:00:00')['prob'],41.7)
 def test_holiday_shift(self):
  override=[{'start_at':'2026-12-29T00:00:00','end_at':'2026-12-29T23:59:00','kind':'holiday'}]
  self.assertFalse(in_maintenance('2026-12-29T12:00:00',override))
  self.assertTrue(in_maintenance('2026-12-30T12:00:00',override))
 def test_explicit_override(self):
  rows=[{'start_at':'2026-12-30T11:00:00','end_at':'2026-12-30T16:00:00','kind':'override'}]
  self.assertFalse(in_maintenance('2026-12-29T12:00:00',rows))
  self.assertTrue(in_maintenance('2026-12-30T12:00:00',rows))
if __name__=='__main__':unittest.main()
