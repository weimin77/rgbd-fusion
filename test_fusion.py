import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import cv2
import numpy as np
import fusion


class FusionTests(unittest.TestCase):
    def test_project_and_save(self):
        frame = dict(frame=1, points=[[0,0,0,500,0],[1,0,0,300,1],[2,0,20,100,0],
                                      [3,100,0,100,0]])
        model = dict(size=[100,80], K=[[100,0,50],[0,100,40],[0,0,1]],
                     D=[0]*5, R=np.eye(3).tolist(), t=[0]*3)
        self.assertEqual(fusion.preview(frame, model)['uv'], [[50,20,100],[50,40,300]])
        image = np.full((80,100,3), [20,40,80], np.uint8)
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)/'test'
            fusion.save(Path(tmp), 'test', dict(image=image,frame=frame), model)
            self.assertEqual({f.name for f in folder.iterdir()},
                             {'rgb.png', 'tof.json', 'model.json', 'depth_mm.png', 'depth_vis.png', 'cloud.ply'})
            preview = cv2.imread(str(folder/'depth_vis.png'))
            self.assertTrue(preview[40,50].any())
            depth = cv2.imread(str(folder/'depth_mm.png'), cv2.IMREAD_UNCHANGED)
            self.assertEqual(depth.dtype, np.uint16)
            self.assertEqual(depth[40,50], 300)
            self.assertEqual(np.count_nonzero(depth), 2)
            self.assertIn('80 40 20', (folder/'cloud.ply').read_text())
            self.assertNotIn('xyz', fusion.preview(frame, model))
            live = fusion.preview(frame, model, include_xyz=True)
            frozen = fusion.preview(frame, model, image=image)
            self.assertEqual(live['xyz'], frozen['xyz'])
            self.assertEqual(len(live['xyz']), len(live['uv']))
            vertices = np.loadtxt(folder/'cloud.ply', skiprows=11)
            np.testing.assert_array_equal(vertices, np.column_stack((frozen['xyz'], frozen['colors'])))
            self.assertNotIn('colors', fusion.preview(frame, model, image=image[:10]))
        self.assertEqual(fusion.preview(dict(frame=2,points=[]), model)['uv'], [])

    def test_rgb_to_tof_zones(self):
        model = dict(size=[100,80], K=[[100,0,50],[0,100,40],[0,0,1]],
                     D=[0]*5, R=np.eye(3).tolist(), t=[0]*3)
        frame = dict(frame=1, points=[[0,0,0,500,0],[47,0,0,300,0],
                                      [1535,1,20,200,0],[4,100,0,100,0]])
        view = fusion.preview(frame, model)
        self.assertEqual(view['zones'], [[1535,50.5,30.0],[47,50.0,40.0]])
        self.assertEqual([view['z'][i] for i,_,_ in view['zones']], [200,300])
        self.assertEqual(fusion.preview(dict(frame=2,points=[]), model)['zones'], [])
        self.assertNotIn('zones', fusion.preview(frame, None))

    def test_tof_input_orientation(self):
        model = dict(size=[100,80], K=[[100,0,50],[0,100,40],[0,0,1]],
                     D=[0]*5, R=np.eye(3).tolist(), t=[0]*3)
        wire = dict(frame=1, width=48, height=32, distances_mm=list(range(1536)),
                    points=[[0,-10,20,100,7],[47,20,10,200,3],[48,-5,5,300,2]])
        frame = fusion.from_board(wire)
        self.assertEqual(frame['distances_mm'], list(range(1536)))
        self.assertEqual(frame['points'], [[0,-10,20,100,7],[47,20,10,200,3],[48,-5,5,300,2]])
        raw = fusion.preview(frame, None)
        self.assertEqual([raw['z'][i] for i in [0,47,48]], [100,200,300])
        projected = fusion.preview(frame, model)
        self.assertEqual(projected['z'], raw['z'])
        self.assertIn([40,20,100], projected['uv'])

    def test_checkerboard(self):
        board = np.kron(np.indices((7,10)).sum(0)%2, np.ones((40,40)))
        img = np.pad((board*255).astype(np.uint8),40,constant_values=255)
        frame = dict(points=[[48*y+x, x*15, y*15, 500, 0] for y in range(8) for x in range(9)])
        with TemporaryDirectory() as tmp:
            result = fusion.sample(Path(tmp),'123',dict(frame=frame,image=cv2.cvtColor(img,cv2.COLOR_GRAY2BGR)),
                                   dict(square=25,roi=[0,0,9,8]),[])
            self.assertEqual(result['points'],72)

    def test_custom_board_review(self):
        board = np.kron(np.indices((6, 9)).sum(0)%2, np.ones((40, 40)))
        gray = np.pad((board*255).astype(np.uint8), 40, constant_values=255)
        frame = dict(points=[[48*y+x, x*15, y*15, 500+x*2, 0]
                             for y in range(3, 11) for x in range(4, 13)])
        frame['points'][0][3] += 100
        pair = dict(frame=frame, image=cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR))
        opts = dict(rows=6, cols=9, square=22.5, roi=[4, 3, 13, 11])
        with TemporaryDirectory() as tmp:
            result = fusion.sample(Path(tmp), '123', pair, opts, [])
            self.assertEqual(len(result['corners']), 40)
            self.assertEqual(result['plane']['outliers'], [148])
            self.assertEqual(len(result['plane']['inliers']), 71)
            self.assertLess(result['plane']['rms'], 1e-6)
            files = list(Path(tmp).glob('*.npz'))
            with np.load(files[0]) as saved:
                self.assertEqual(fusion.board_params(saved), (6, 9, 22.5))
            with self.assertRaisesRegex(ValueError, '已有样本'):
                fusion.sample(Path(tmp), '124', pair, dict(opts, rows=7), files)
            for invalid in [dict(cols=3), dict(rows=5.5), dict(square=0)]:
                with self.assertRaises(ValueError):
                    fusion.board_params(dict(opts, **invalid))

    def test_calibration(self):
        self.check_calibration(7, 10, 25, {})
        self.check_calibration(6, 9, 22.5, dict(rows=6, cols=9))

    def check_calibration(self, rows, cols, square, metadata):
        rng = np.random.default_rng(0)
        K = np.array([[900.,0,640],[0,910,360],[0,0,1]])
        R = cv2.Rodrigues(np.array([.02,-.03,.09]))[0]
        t = np.array([42.,-15,8])
        grid = np.zeros(((rows-1)*(cols-1),3),np.float32)
        grid[:,:2] = np.mgrid[:cols-1,:rows-1].T.reshape(-1,2)*square
        with TemporaryDirectory() as tmp:
            for i in range(18):
                rv = rng.uniform(-.55,.55,3)
                tv = rng.uniform([-210,-130,510],[10,0,790])
                corners = cv2.projectPoints(grid,rv,tv,K,np.zeros(5))[0]
                points = (grid @ cv2.Rodrigues(rv)[0].T + tv - t) @ R
                points += rng.normal(0,1,points.shape)
                points[:3,2] += 90
                np.savez(Path(tmp)/f'{i}.npz',corners=corners,points=points,size=[1280,720],square=square,**metadata)
            m = fusion.solve(list(Path(tmp).glob('*.npz')))
            self.assertNotIn('mirror_x', m)
            np.testing.assert_allclose(m['R'],R,atol=.005)
            np.testing.assert_allclose(m['t'],t,atol=2)
            self.assertLess(m['plane'],2)

    def test_degenerate(self):
        with self.assertRaises(ValueError):
            fusion.fit_planes([None]*10,np.tile([0.,0.,1.],(10,1)),np.ones(10))
