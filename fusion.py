import json
import cv2
import numpy as np
from scipy.optimize import least_squares


def from_board(frame):
    """Validate the frame without changing TMF8829 beam order or XYZ."""
    if (frame['width'], frame['height'], len(frame['distances_mm'])) != (48, 32, 1536):
        raise ValueError('需要 48×32 模式')
    return frame


def cloud(frame):
    """Board XYZ (mm, Y up) -> camera convention (mm, Y down)."""
    p = np.asarray(frame['points'], dtype=np.int32).reshape(-1, 5)
    xyz = np.zeros((32*48, 3), np.float64)
    xyz[p[:, 0]] = p[:, 1:4] * [1, -1, 1]
    return xyz.reshape(32, 48, 3)


def project(xyz, model, *, with_zones=False):
    w, h = model['size']
    zones = np.flatnonzero(xyz[..., 2] > 0)
    p = xyz.reshape(-1, 3)[zones]
    p = p @ np.array(model['R']).T + model['t']
    front = p[:, 2] > 0
    p, zones = p[front], zones[front]
    if not len(p):
        empty = (np.empty((0, 2), int), p)
        return (*empty, []) if with_zones else empty
    zeros = np.zeros(3)
    pixels = cv2.projectPoints(p, zeros, zeros, np.array(model['K'], float),
                               np.array(model['D'], float))[0].reshape(-1, 2)
    uv = pixels.round()
    keep = (uv >= 0).all(1) & (uv < [w, h]).all(1)
    uv, p = uv[keep].astype(int), p[keep]
    # Nearest surface wins when multiple samples land on one RGB pixel.
    order = p[:, 2].argsort()
    _, first = np.unique(uv[order, 1]*w + uv[order, 0], return_index=True)
    chosen = order[first]
    if with_zones:
        # Keep the original sensor index through clipping and the RGB z-buffer.
        coords = pixels[keep][chosen].clip([0, 0], [w-1, h-1]).round(3)
        mapping = [[int(i), u, v] for i, (u, v) in zip(zones[keep][chosen], coords.tolist())]
        return uv[chosen], p[chosen], mapping
    return uv[chosen], p[chosen]


def preview(frame, model, *, include_xyz=False, image=None):
    xyz = cloud(frame)
    z = xyz[..., 2].astype(int)
    result = dict(frame=frame['frame'], z=z.ravel().tolist(),
                  valid=int(np.count_nonzero(z)), uv=[])
    if model:
        uv, p, result['zones'] = project(xyz, model, with_zones=True)
        if include_xyz or image is not None:
            result['xyz'] = p.round(3).tolist()
        if image is not None and tuple(image.shape[1::-1]) == tuple(model['size']):
            result['colors'] = image[uv[:, 1], uv[:, 0], ::-1].tolist()
        result.update(size=model['size'], uv=np.column_stack((uv, p[:, 2].round())).astype(int).tolist())
    return result


def plane_points(points, *, return_mask=False):
    if len(points) < 24:
        raise ValueError('至少框选 24 个有效深度点')
    rng = np.random.default_rng(42)
    a, b, c = points[np.array([rng.choice(len(points), 3, replace=False)
                               for _ in range(160)])].transpose(1, 0, 2)
    normals = np.cross(b-a, c-a)
    norm = np.linalg.norm(normals, axis=1)
    distances = np.abs(normals @ points.T - (normals*a).sum(1)[:, None])
    masks = distances < (12*norm[:, None])
    mask = masks[masks.sum(1).argmax()]
    inliers = points[mask]
    if len(inliers) < max(24, .75*len(points)):
        raise ValueError('板面离群点过多，请缩小选区或检查深度')
    _, s, vt = np.linalg.svd(inliers-inliers.mean(0), full_matrices=False)
    if s[1]/np.sqrt(len(inliers)) < 10 or s[2] > .45*s[1]:
        raise ValueError('板面过窄或噪声过大')
    n = vt[-1]
    normal = n if n @ inliers.mean(0) > 0 else -n
    if return_mask:
        return inliers, normal, mask
    return inliers, normal


def board_params(opts):
    # Rows and columns count squares. Old samples used a fixed 10 x 7 board.
    rows, cols = float(opts.get('rows', 7)), float(opts.get('cols', 10))
    square = float(opts['square'])
    if not all(n.is_integer() and 4 <= n <= 100 for n in (rows, cols)):
        raise ValueError('棋盘行列数应为 4 到 100 的整数（按方格计）')
    if not 1 <= square <= 1000:
        raise ValueError('请输入 1 到 1000 mm 的单格边长')
    return int(rows), int(cols), square


def sample_config(f):
    return tuple(map(int, f['size'])), board_params(f)



def sample(data, token, pair, opts, files):
    img = pair['image']
    size = img.shape[1::-1]
    rows, cols, square = board_params(opts)
    if files:
        with np.load(files[0]) as ref:
            resolution, board = sample_config(ref)
            if (size, (rows, cols, square)) != (resolution, board):
                raise ValueError(f'已有样本使用 {resolution[0]}×{resolution[1]}、{board[0]} 行 {board[1]} 列、边长 {board[2]:g} mm，请保持一致')
    x, y, u, v = opts['roi']
    xyz = cloud(pair['frame'])[y:v, x:u]
    valid = xyz[..., 2] > 0
    points, normal, mask = plane_points(xyz[valid], return_mask=True)
    iy, ix = np.nonzero(valid)
    pixels = (iy + y)*48 + ix + x
    residuals = (points - points.mean(0)) @ normal
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    ok, corners = cv2.findChessboardCornersSB(gray, (cols-1, rows-1))
    if not ok:
        raise ValueError(f'找不到 {cols-1}×{rows-1} 内角点，请拍全棋盘并保持清晰')
    path = data / f'sample-{token}.npz'
    with path.open('xb') as out:
        np.savez_compressed(out, corners=corners.astype(np.float32), points=points,
                            size=size, rows=rows, cols=cols, square=square, roi=opts['roi'], image=img,
                            frame=json.dumps(pair['frame']))
    return dict(points=len(points), corners=corners.reshape(-1, 2).tolist(),
                rows=rows, cols=cols, square=square,
                plane=dict(inliers=pixels[mask].tolist(), outliers=pixels[~mask].tolist(),
                           normal=normal.tolist(), rms=float(np.sqrt(np.mean(residuals**2)))))


def fit_planes(groups, normals, offsets):
    # Initialize rotation by aligning oriented plane normals, then solve n.t.
    if np.linalg.svd(normals, compute_uv=False)[-1] < .15*np.sqrt(len(groups)):
        raise ValueError('法向分布不足，请分别向左右和上下倾斜棋盘')
    filtered, source = zip(*(plane_points(p) for p in groups))
    u, _, vt = np.linalg.svd(normals.T @ np.array(source))
    R = u @ np.diag([1, 1, np.linalg.det(u@vt)]) @ vt
    t = np.linalg.lstsq(normals, offsets - np.array([
        n @ R @ p.mean(0) for n, p in zip(normals, filtered)
    ]), rcond=None)[0]

    def residual(x):
        rot = cv2.Rodrigues(x[:3])[0]
        return np.concatenate([p @ (n @ rot) + n @ x[3:] - d
                               for n, p, d in zip(normals, filtered, offsets)])

    fit = least_squares(residual, np.r_[cv2.Rodrigues(R)[0].ravel(), t],
                        x_scale='jac', loss='soft_l1', f_scale=5)
    rms = float(np.sqrt(np.mean(fit.fun**2)))
    if not fit.success or rms > 20:
        raise ValueError(f'板面拟合失败，RMS {rms:.1f} mm，请核对选区和格长')
    return cv2.Rodrigues(fit.x[:3])[0], fit.x[3:], rms


def solve(files):
    if len(files) < 10:
        raise ValueError('至少需要 10 组标定样本')
    corners, groups = [], []
    with np.load(files[0]) as first:
        size, board = sample_config(first)
    rows, cols, square = board
    grid = np.zeros(((cols-1)*(rows-1), 3), np.float32)
    grid[:, :2] = np.mgrid[:cols-1, :rows-1].T.reshape(-1, 2)*square
    for path in files:
        with np.load(path) as f:
            detected = f['corners']
            if sample_config(f) != (size, board) or len(detected) != len(grid):
                raise ValueError(f'{path.name} 的分辨率、棋盘参数或角点数量不一致')
            corners.append(detected)
            groups.append(f['points'])
    rms, K, D, rv, tv = cv2.calibrateCamera([grid]*len(files), corners, size,
                                            None, None, flags=cv2.CALIB_FIX_K3)
    if not np.isfinite(rms) or rms > 1.5:
        raise ValueError(f'RGB 重投影 RMS {rms:.2f} px，请检查棋盘及图像')
    normals = np.array([cv2.Rodrigues(r)[0][:, 2] for r in rv])
    offsets = (normals*np.array(tv).reshape(-1, 3)).sum(1)
    normals[offsets < 0] *= -1
    R, t, plane = fit_planes(groups, normals, abs(offsets))
    return dict(size=size, K=K.tolist(), D=D.ravel().tolist(), R=R.tolist(),
                t=t.tolist(), rms=rms, plane=plane, samples=len(files), rows=rows, cols=cols, square_mm=square)


def write_ply(path, p, colors):
    np.savetxt(path, np.column_stack((p, colors)),
               fmt='%.3f %.3f %.3f %d %d %d', comments='',
               header=f'''ply
format ascii 1.0
comment RGB camera frame, millimeters
element vertex {len(p)}
property float x
property float y
property float z
property uchar red
property uchar green
property uchar blue
end_header''')


def _depth_palette():
    ticks = [0, 250, 500, 750, 1000, 1500, 2000, 3000]
    # Equal color intervals give more contrast at close range.
    levels = np.linspace(0, 120, len(ticks))
    hsv = np.full((1, 121, 3), (0, 215, 245), np.uint8)
    hsv[0, :, 0] = np.arange(121)
    palette = cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)[0]
    lut = np.interp(np.arange(3001), ticks, levels).round().astype(np.uint8)
    return ticks, palette, lut


TICKS, PALETTE, LUT = _depth_palette()


def depth_colors(depth):
    colors = PALETTE[LUT[np.minimum(depth, 3000)]]
    colors[depth == 0] = 0
    return colors


def measured_depth(frame, model):
    uv, points = project(cloud(frame), model)
    depth = np.zeros(model['size'][::-1], np.uint16)
    depth[uv[:, 1], uv[:, 0]] = np.clip(points[:, 2].round(), 1, 65535)
    return depth, uv, points


def depth_visualization(depth):
    """8-bit display copy. Use the same near-weighted scale across all frames."""
    h, w = depth.shape
    ticks, palette = TICKS, PALETTE
    colors = depth_colors(depth)
    # Enlarge sparse samples only in the preview, preserving their centers.
    y, x = np.nonzero(depth)
    centers = colors[y, x]
    for row, col, color in zip(y, x, centers):
        cv2.circle(colors, (int(col), int(row)), 3, color.tolist(), -1)
    colors[y, x] = centers

    width = max(w, 680)
    canvas = np.zeros((h+112, width, 3), np.uint8)
    canvas[:h, :w] = colors
    canvas[h:] = (30, 24, 19)
    def label(text, x, y):
        cv2.putText(canvas, text, (x, h+y), cv2.FONT_HERSHEY_SIMPLEX,
                    .55, (233, 239, 245), 1, cv2.LINE_AA)

    label(f'MEASURED    /    Z (mm)    /    {np.count_nonzero(depth):,} pixels', 30, 30)
    label('Black = no data', width-172, 30)
    left, right = 44, width-48
    canvas[h+46:h+62, left:right+1] = palette[np.linspace(0, 120, right-left+1).round().astype(int)]
    for x, tick in zip(np.linspace(left, right, len(ticks)), ticks):
        text = str(tick) + ('+' if tick == ticks[-1] else '')
        tw = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, .55, 1)[0][0]
        label(text, round(x)-tw//2, 90)
    return canvas


def save_preview(path, depth):
    if not cv2.imwrite(str(path), depth_visualization(depth)):
        raise OSError('深度预览图写入失败')


def save(data, token, pair, model):
    img, frame = pair['image'], pair['frame']
    folder = data / token
    folder.mkdir(exist_ok=True)
    (folder/'tof.json').write_text(json.dumps(frame))
    if not cv2.imwrite(str(folder/'rgb.png'), img):
        raise OSError('RGB 写入失败')
    if model is None or list(img.shape[1::-1]) != list(model['size']):
        return dict(path=str(folder)+'（仅原始数据，缺少匹配标定）')
    depth, uv, p = measured_depth(frame, model)
    x, y = uv.T
    if not cv2.imwrite(str(folder/'depth_mm.png'), depth):
        raise OSError('深度写入失败')
    save_preview(folder/'depth_vis.png', depth)
    (folder/'model.json').write_text(json.dumps(model))
    colors = img[y, x, ::-1]
    write_ply(folder/'cloud.ply', p, colors)
    return dict(path=str(folder)+f'（实测 {len(p)} 点）')
