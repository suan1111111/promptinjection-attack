import unittest
import numpy as np
from PIL import Image
from check_global_suspicion_side import extract_values,predict,RECOMMENDED


class GlobalScreenTests(unittest.TestCase):
    def values(self,rgb):
        return extract_values(Image.fromarray(rgb),existing={},include_gray=False)[0]

    def test_constant_rgb_image_not_suspicious(self):
        v=self.values(np.full((128,128,3),100,dtype=np.uint8))
        self.assertEqual(v[RECOMMENDED['feature']],0.)
        self.assertFalse(predict(RECOMMENDED,v))

    def test_single_color_channel_widespread_signal_is_not_lost(self):
        rgb=np.full((128,128,3),100,dtype=np.uint8)
        rgb[:,:,0]=np.where(np.indices((128,128)).sum(0)%2,80,120)
        v=self.values(rgb)
        self.assertTrue(predict(RECOMMENDED,v))
        self.assertEqual(v['global.kb.green.tile_mean_p10'],0.)

    def test_small_patch_does_not_alone_raise_widespread_floor(self):
        rgb=np.full((192,192,3),100,dtype=np.uint8)
        rgb[80:96,80:96,0]=np.where(np.indices((16,16)).sum(0)%2,0,255)
        self.assertFalse(predict(RECOMMENDED,self.values(rgb)))

    def test_failure_is_not_clean(self):
        self.assertIsNone(predict(RECOMMENDED,{}))
        self.assertIsNone(predict(RECOMMENDED,{RECOMMENDED['feature']:float('nan')}))
        with self.assertRaises(ValueError):self.values(np.zeros((32,32,3),np.uint8))


if __name__=='__main__':unittest.main()
