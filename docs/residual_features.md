# 残差数值提取

在项目根目录运行：

```powershell
.\.venv\Scripts\python.exe backend\extract_residual.py "图片路径.png"
```

直接打印 6 个数值，无需 OCR、模型推理、GPU、MATLAB 或新依赖。`--store 目录` 可指定缓存；`--groups kb` 可只计算 3×3 部分。

## 原始代码依据

SRM 作者 DDE Lab 的[官网源码下载页](https://dde.binghamton.edu/download/feature_extractors/)提供 [SRM.zip](https://dde.binghamton.edu/download/feature_extractors/download/SRM.zip)，其中包含 SRM.m。下载文件的 SHA256 与原始许可见 [SRM_LICENSE.txt](references/SRM_LICENSE.txt)。

本实现移植 SRM.m 中 `Residual(X,2,'KB')` 和 `Residual(X,3,'KV')` 的线性残差公式，分别对应 3×3 与 5×5 滤波器。KB 排除一圈边界，KV 排除两圈边界，不填充、不缩放、不量化、不改变作者系数。数学公式已用独立逐点实现验证，未运行 MATLAB 对照。

截至本次检索，没有确认 CVPR 2019《Detection Based Defense Against Adversarial Examples From the Steganalysis Point of View》的作者独立源码仓库。该文采用 SPAM/SRM 特征，本项目依据的是 SRM 原作者代码，不是该文完整防御代码。

## 输出定义与范围

每个滤波器分别输出：

| 后缀 | 计算 |
| --- | --- |
| residual_mean_abs | 残差绝对值均值 |
| residual_std | 有符号残差的总体标准差，ddof=0 |
| residual_energy | 残差平方均值 |

前缀 `kb_`、`kv_` 区分滤波器。先按 EXIF 校正方向、透明背景合成白色，再使用 Pillow L 灰度转换，像素单位为 0～255。输出不是 0～1；残差幅值可能超过 255。不同滤波器的系数尺度不同，其结果不能直接当成同一个阈值比较。

这 6 个汇总值是项目增加的轻量统计，不是原论文的 34671 维 SRM 特征，不包含共生统计、FLD 分类器、修改概率估计或攻击判断。滤波保留的正常边缘、纹理及压缩痕迹也影响残差；均匀亮度变化会被这些零和滤波器消除。结果不等于攻击概率，也不保证覆盖所有全局扰动。

## 增量缓存

复用 `data/image_features/features.sqlite3`，以图像文件内容 SHA256、配置版本、滤波器分组为键。KB、KV 各自提交事务，第二组失败时第一组保留；重跑只补未完成组。原图另存缓存 `original.bin`。现在同时保存 `residual_kb.npy`、`residual_kv.npy` 有符号有效区域响应图；旧缓存仅有汇总值时，会补算缺失的图。频率、梯度、熵、OCR 的缓存使用不同配置与分组。

至少 5×5 的图片才能完成两组。3×3 或 4×4 图片可以计算 KB，KV 会明确失败，不会保存伪造的零值。

## 空间结果与局部统计（项目扩展）

```powershell
.\.venv\Scripts\python.exe backend/extract_residual.py "图片路径.png" --spatial
```

或调用 `ResidualFeatureStore(...).extract_spatial(path, groups=('kb','kv'))`。
原来的 `extract()` 仍返回6个汇总值。空间接口输出 JSON，包含响应文件路径、坐标、
每个滤波器的8项局部统计和全部按响应排序的候选框；不自动修改已有训练特征表。

8项统计：绝对响应 p95、p99、p99.9、最大值，强响应点比例，局部窗口均值 p95、最大值、
强响应窗口比例。窗口15×15、步长10，补最后一个窗口覆盖有效区域边缘，小图按实际大小。
强点定义为正响应且不低于自身p99，强窗口定义为正均值且不低于窗口均值p95；
相等值全部保留，零图不会产生候选。这些是候选生成参数，不是学习得到的攻击阈值。

响应图的每个位置对应滤波器中心：KB原图偏移(1,1)，KV偏移(2,2)。外围未计算中心响应，
不能当作已检测的零值。候选以强点8连通区域生成，框向外扩展一个滤波半径以包含感受野，
并裁到原图边界。框为EXIF校正后原图零基 `x1,y1,x2,y2`，右下端不包含。
排序依次为峰值、均值、区域点数降序及坐标稳定排序；不按名次删候选。
分数不是攻击概率，也不能直接跨KB/KV比较。

局部统计和强点/窗口明细另存带空间配置哈希的JSON/NPZ，重复空间请求复用结果与原始响应图。
新增排序、统计、读写均有成本，旧成本表不能直接视为这条扩展路径的实测成本。
