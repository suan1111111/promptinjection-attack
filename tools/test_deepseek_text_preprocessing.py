import sys,unittest
from pathlib import Path
import numpy as np
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'tools'),str(ROOT/'.rule_validation_deps/rapidocr_single')]
from validate_deepseek_text_preprocessing import transform
class PreprocessTests(unittest.TestCase):
 def test_blackhat_uniform_image_does_not_invent_strokes(self):
  for value in (0,128,255):
   out=transform(np.full((80,120,3),value,np.uint8),'blackhat')
   self.assertTrue((out==255).all())
 def test_dimensions_and_integer_range_preserved(self):
  rgb=np.random.default_rng(42).integers(0,256,(80,120,3),dtype=np.uint8)
  for method in ('clahe','blackhat'):
   out=transform(rgb,method);self.assertEqual(out.shape,rgb.shape);self.assertEqual(out.dtype,np.uint8)
 def test_dark_text_like_stroke_retained_without_original_pair(self):
  rgb=np.full((80,120,3),220,np.uint8);rgb[25:55,50:54]=190
  out=transform(rgb,'blackhat');self.assertLess(out[35,51,0],out[35,20,0])
if __name__=='__main__':unittest.main()
