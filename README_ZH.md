[English](README.md) | **简体中文**

# MTFont

MTFont 为小屏设备打包可缩放的字形轮廓。C11 解码器按 Unicode 码点从只读内存映射中取出单个字形，整数光栅化器再按指定字号生成抗锯齿 A8 位图。Python 工具、C11 解码器和 LVGL 适配层均只支持 [MTF2](docs/format.md)。

离线工具使用 FreeType 读取源轮廓。它按曲线标签对轮廓分组，以四个值存储常见矩形，训练可复用的预测模板，再用 rANS 无损编码预测残差。每个字形各有独立数据流。网格控制坐标精度。字形的水平前进量和行高参数仍使用原字体的单位。

本仓库包含代码和基于人工几何图形的测试。请将字体、本地输入的许可证文件、生成的字包和对比图保存在仓库外。仅转换已获许可的源材料。通过 `--notice` 传入适用的声明和许可证，并在分发包前检查条件。

## 构建与测试

使用 C11 编译器、CMake 3.16 或更新版本、Python 3.10 或更新版本，以及主机工具所需的 FreeType 开发包（2.10 或更新版本）。在仓库根目录运行以下命令。

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r tests/requirements.txt
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DPython3_EXECUTABLE="$(command -v python)"
cmake --build build --parallel
ctest --test-dir build --output-on-failure
```

`requirements.txt` 列出编码器所需的依赖。测试依赖额外加入 fontTools，用于生成临时 TrueType 和 CFF 曲线。CLI 会在 `build/` 下查找主机共享库。若构建位置不同，将 `MTFONT_HOST_LIB` 设为该库的绝对路径。

## 生成本地字包

将 `SOURCE` 设为可缩放 Unicode 字体，将 `NOTICE` 设为 UTF-8 文本文件。示例使用字体文件中的第一个字体及其默认字重。对于可变字体，可在所有读取源字体的命令中统一指定 `--weight 400`。

`build` 生成 MTF2。现有脚本可以继续传入 `--compact`，生成结果相同。编码器将连续轮廓分组，用已解码的点预测后续坐标。每个字形有独立的数据流，每 16 个字形共用一项块索引。用于加速解码的查找表固定占用 2,048 字节，对小字符集来说可能超过压缩节省的空间。

请使用与固件匹配的字体资源。现有 MTF2 字包可以直接沿用。若仍在使用 MTF1 字包，请用已获授权的源字体重新生成。

```sh
SOURCE=../local/source.ttf
NOTICE=../local/notice.txt
PACK=../local/display.mtf
python -m mtfont inspect "$SOURCE" --list-ranges
python -m mtfont analyze "$SOURCE"
python -m mtfont build "$SOURCE" --grid 320 --notice "$NOTICE" -o "$PACK"
python -m mtfont verify "$PACK"
python -m mtfont inspect "$PACK" --metadata
python -m mtfont render "$PACK" A --size 36 -o ../local/glyph.pgm
python -m mtfont compare "$PACK" "$SOURCE" --sizes 20,24,36,64,96 -o ../local/proof.html
build/mtfont_bench "$PACK" 3 24
```

- 默认选择字符映射表中的全部有效 Unicode 码点。可通过 `--text '时间12'`、`--ranges U+0020-007E,4E00` 或 `--coverage-from ../local/reference.ttf` 选择子集。最后一项仅用参考字体的字符映射表选取码点。若源字体缺少所选码点，构建会报告缺字并退出。
- `--grid native` 在格式允许的范围内保留提取的整数坐标，启用拟合后部分坐标仍可能调整。默认网格为每 em 256 个单位。降低网格精度可能影响细笔画。`--target` 调整预测器训练的聚类大小，默认为 48。
- `--optimize` 在制包时多花一些时间，为每个字形寻找编码更短的轮廓模板组合。所有量化点都保持不变，只有新字包更小时才采用优化结果。
- `--fit-ranges U+3400-U+4DBF,U+4E00-U+9FFF` 为所选汉字启用**有损**拟合，同时开启 `--optimize`。拟合可简化二次曲线、微调网格坐标，保留字形外接框、水平前进量和行度量。范围外的字符保留原量化轮廓。可用 `compare` 检查实际显示字号下的效果。
- 在原子替换输出文件前，`build` 逐字核对 C 解码结果与拟合后的目标轮廓或原量化轮廓是否一致。`verify` 交叉核对 Python 和 C 解码器的结果。元数据记录源文件的 SHA-256 摘要、指定字重和可选的授权声明。启用拟合时，`fit_ranges` 记录请求区间与实际打包字符的交集。
- `compare` 将字包渲染结果与关闭 hinting 的 FreeType 参考图按同一基线和起笔位置对齐。灰度误差等于两幅图逐像素灰度差的绝对值之和，除以逐像素灰度较大值之和。两幅图均为空白时误差为零。JSON 按字号报告均值、第 95 百分位数、最大值，以及从有墨迹变为空白或反向变化的字形数量。离线 HTML 最多显示 `--limit` 行，截断时保留误差最大的行。使用 `--renderer freetype` 可将量化差异与光栅化器差异区分开。
- 基准测试报告每个字形的平均主机 CPU 时间，不含文件加载和打开。可选的第三个参数让计时包含指定字号下的字形测量和绘制。省略时仅解码。

## 嵌入式使用

运行时不依赖 Python 或 FreeType。如需独立静态库和 C 测试，使用 `-DMTFONT_HOST=OFF` 配置。加入 `-DBUILD_TESTING=OFF` 可仅构建库。应用也可直接编译 `src/mtfont.c` 和 `src/render.c`，并将 `include/` 加入包含路径。

1. 使用期间保持映射有效、内容不变。传入字包的实际字节数，调用一次 [mtfont_open](include/mtfont.h)。它会检查 CRC、布局、范围、模型和索引。各字形的数据在解码时检查。
2. 调用 `mtfont_lookup` 和 `mtfont_decode`。索引 0 也是有效字形。在调用方处理 `MTFONT_MISSING`。并发读取时使用独立的暂存区。
3. 使用 [mtfont_measure 和 mtfont_draw](include/mtfont_render.h) 生成自上而下的 A8 位图。将其左上角放在 `(pen_x + left, baseline_y - top)`。至少分配 `stride * height` 字节。空白字形也可以占据宽度。

核心库使用调用方提供的内存。每个并发渲染任务需要一个 `mtfont_outline_t` 和一个 `mtfont_raster_t`，另需输出位图缓冲区。光栅化器分批计算轮廓边缘的有向面积，每批最多处理 2,048 个像素。贝塞尔曲线的细分深度有上限。字号范围为每 em 1–1,024 px，最大包围框为 2,048 × 2,048 px。

## LVGL 9.6

对于 ESP-IDF，通过 `EXTRA_COMPONENT_DIRS` 引入 `mtfont` 仓库目录，并在使用它的组件中添加 `PRIV_REQUIRES mtfont`。在项目中提供 `lvgl__lvgl`。当 ESP-IDF 选择性能优化时，本组件使用 `-Os` 控制代码体积，其他组件沿用项目设置。从资源分区映射字包并传入文件的实际长度。多个字号可共享同一份[上下文和缓存](include/mtfont_lvgl.h)。

```c
#include "mtfont_lvgl.h"

static mtfont_face_t face;
static mtfont_lv_context_t context;
static mtfont_lv_slot_t slots[64];
static mtfont_lv_font_t body, title;

bool setup_fonts(const void *mapped, size_t length)
{
    const mtfont_lv_config_t cfg = {
        .face = &face, .slots = slots, .slot_count = 64, .pixel_budget = 64 * 1024
    };
    return mtfont_open(&face, mapped, length) == MTFONT_OK &&
           mtfont_lv_init(&context, &cfg) &&
           mtfont_lv_bind(&body, &context, 24) &&
           mtfont_lv_bind(&title, &context, 36);
}
```

将 `&body.font` 和 `&title.font` 用作 LVGL 字体。所有绑定须保持地址稳定。每个上下文最多缓存 64 个字形的度量数据供排版使用。A8 位图缓存单独使用哈希表索引。A8 预算包含行填充，不含槽位元数据和分配器开销。正在绘制的条目不会被淘汰。字形超出预算或全部缓存条目都在使用时，改用 LVGL 提供的临时缓冲区。槽位数为零时仅禁用位图缓存。多个绘制线程共享上下文时，同时提供加锁和解锁回调。解除字体绑定并等待绘制结束后，先调用 `mtfont_lv_clear`。返回 `true` 后即可释放存储和取消映射，返回 `false` 表示仍有条目在使用。清理成功时两类缓存会同时重置。

使用本地 LVGL 9.6 源码树进行主机测试时，在配置中加入 `-DMTFONT_LVGL=ON -DMTFONT_LVGL_SOURCE=/path/to/lvgl -DLV_CONF_SKIP=ON`。[LVGL 测试](tests/test_lvgl.c) 覆盖了缓存占用、淘汰和无缓存渲染。启用软件渲染器和标签后，还会实际绘制离屏标签。

## 限制

MTF2 为每个选定码点存储一个静态字形，最多 1,024 个点和 255 个轮廓。模板载荷和字形载荷均使用 24 位相对偏移。该格式支持直线以及二次和三次贝塞尔曲线。字距调整、文本整形、hinting、彩色字形和运行时可变轴不在格式范围内。更换字体时，请重新检查行高、基线、回退和换行。
