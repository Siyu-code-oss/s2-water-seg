# Sentinel-2 水体分割与波段选择

《多光谱水体分割的波段增益与区域异质性》配套代码与统计数据

https://github.com/Siyu-code-oss/s2-water-seg

同一网络在 30 个区域上比较 7 种输入。影像覆盖范围相交的区域划入同一空间组，共 23 组。每折训练、验证、测试区域数分别为 19、5、6。每种输入采用相同的五折划分和 3 个随机种子（42、43、44），共 105 次训练和 105 次留出集测试。每个区域仅在一折中用于测试。

## 从公开计数复算论文结果

从仓库根目录运行。此步骤只需 Python 3 和 NumPy，无需显卡、影像或模型权重。

```bash
python tools/check_paper.py
python tools/paper_statistics.py
```

第一条命令将 630 条逐区记录与 105 条测试汇总逐项核对，在临时目录重算并校验 5 张统计表，并复核近红外与短波红外的获益区域数。第二条命令将统计表写入 `analysis_output/`，可用 `--out` 指定其他目录。

| 论文内容 | 文件 | 说明 |
| --- | --- | --- |
| 图1、表1 | `S2_spatial_v2/plan.json`、`folds.csv`、`regions.csv` | 影像标识、空间组与五折划分 |
| 逐区计数 | `results/region_counts.csv` | 配置、测试折、种子、区域及三种评价条件下的 TP、FP、FN、TN |
| 表2 | `results/configs.csv` | 区域等权、空间组等权、折均和像元合并 IoU |
| 图2 | `results/contrasts.csv` | 配对差、三次方向一致性、空间组重抽样区间及敏感性分析 |
| 表3、图3所列区域 | `results/by_region.csv` | 全区三次配对均值、各次差值和每百个参考水体像元的错漏分变化。图3局部窗口取种子 42 |
| 水体丰度与获益区域 | `results/abundance.csv`、`overlap.csv` | 丰度分组、排除极小样本区后的结果、E 与 C13 相对 B 三次均提高的区域交集 |

### 计算方法

对同一测试区、同一种子计算两种配置的 IoU 差值（目标减对照，单位为百分点），先在区域内对 3 次差值取均值，再对 30 个区域等权汇总。绝对差先在区域内平均再取绝对值。`positive_all` 表示三次均提高的区域数。`over_one_all` 要求三次均提高超过 1 个百分点。

- 主结果 `fixed` 使用标签为 0 或 1 且原始 13 个波段均为正的像元，水体判定条件为概率大于 0.50。`validation` 使用验证集选定阈值。`relaxed` 使用至少一个波段为正的有标签像元，阈值仍为 0.50。
- 空间组重抽样使用 NumPy 随机种子 20261216。有放回抽取 23 组，保留组内全部区域和种子，共 20 000 次。第 2.5 与 97.5 百分位数反映固定划分和已训练模型下的空间构成差异。
- 水体丰度为参考水体像元数除以有效像元数，按未舍入的样本中位数分组（约 0.5013%，每组 15 区）。分组结果属于样本内描述。
- B 相对 RGB 的平均增益为 25.94 个百分点，24 个区域三次均获益。E 相对 C13 的平均差为 0.14 个百分点，逐区绝对差均值为 2.98 个百分点。
- 第 2.5 节以 `results/by_region.csv` 中 `target=E`、`control=B` 的 30 行为准。对 3 个种子取平均后，`mean_pp>0` 的区域有 21 个。其中，`delta_fp_per_100` 与 `delta_fn_per_100` 同为负值的有 6 个，前者为负且后者为正的有 9 个，前者为正且后者为负的有 6 个。
- `results/测试指标_逐标签.csv` 和 `测试指标_配置汇总.md` 按折合并像元。折均值与区域等权均值的权重不同。

### 波段配置

| 配置 | 波段 |
| --- | --- |
| RGB | B2、B3、B4 |
| A | B1、B2、B3、B4 |
| B | B2、B3、B4、B8 |
| D | 同 B，B8 按 6 × 6 有效像元均值模拟 60 m，再双线性回采样至 10 m |
| E | B 增加 B11、B12 |
| F | B 增加 B5、B6、B7、B8A |
| C13 | B1 至 B12，含 B8A，共 13 个光谱波段 |

## 从原始影像训练和测试

实验环境见 `requirements.txt`。训练需兼容的 CUDA 环境。请另行获取 [FloodsNet 的 USGS 子集](https://doi.org/10.5281/zenodo.8298840)，按数据许可使用。下方将 `/path/to/usgs` 替换为直接包含 `usgs_wv2_*_S2.tif` 和 `usgs_wv2_*_CLASS.tif` 的目录。准备时核对源影像校验值、标签网格和区域计数。准备与正式测试阶段要求新建输出目录，请保留原始数据和已完成的实验。

以下使用单卡。多卡运行时将 `--gpus 0` 改为可用设备列表，例如 `--gpus 0,1,2,3`。在每一步通过后再进行下一步。

```bash
python -m pip install -r requirements.txt
python S2_spatial_v2/prepare.py --data /path/to/usgs
python S2_spatial_v2_ext/prepare.py --data /path/to/usgs --work S2_spatial_v2_ext/run_v2_ext
python S2_spatial_v2_ext/make_d_b8.py S2_spatial_v2_ext/run_v2_ext
python S2_spatial_v2_ext/verify_d_visible.py --work S2_spatial_v2_ext/run_v2_ext
python tools/runner_train.py --gpus 0
python tools/verify_selection.py --work run_v2
python tools/runner_ext.py --gpus 0 --wait-gpus=
python tools/verify_selection.py --work run_v2_ext
python tools/runner_test.py --which base --gpus 0
python tools/runner_test.py --which ext --gpus 0
python tools/verify_test.py --which base
python tools/verify_test.py --which ext
python tools/paper_statistics.py --metrics-root .
```

最后一步从两套工作目录的 `<tag>/test/metrics.json` 读取逐区计数。工作目录分别为 `S2_spatial_v2/run_v2` 和 `S2_spatial_v2_ext/run_v2_ext`。不同硬件与依赖版本可能带来训练波动。仓库提供按原实验结果复算的计数，不包含影像、标签、模型权重或整景预测图。

## 许可

代码沿用 [MIT 许可](LICENSE)。数据集和卫星产品受各自使用条款约束。
