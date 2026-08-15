# PDD Product Image Replace

一个可复用的 Codex Skill：使用产品实拍图生成四向白底参考图，再依据拼多多或其他电商平台的对标主图逐张生成适配提示词，并通过 OpenAI 兼容的图片编辑接口并行完成商品替换、品牌清理、去重、质检与打包。

## 功能

- 使用多张产品实拍图生成一张四向白底产品图。
- 解压 ZIP 或扫描目录中的 JPG、PNG、WEBP 对标图。
- 生成模板索引、SHA-256 去重结果、对标图总览和逐图提示词映射。
- 由 Codex 根据每张图的场景、动作、产品数量和信息区生成适配提示词。
- 将对标商品替换为指定产品，并去除原 Logo、品牌名、卡通人物、水印、包装及产品印刷。
- 使用受控线程池并行生成，支持超时、限流和上游错误重试。
- 相同模板只请求一次，再回填到所有原始套装位置。
- 自动输出 JPG、`manifest.json`、质检总览和交付 ZIP。

## 工作流程

```mermaid
flowchart LR
    A[产品实拍图] --> B[四向白底参考图]
    C[对标主图或 ZIP] --> D[模板索引与总览]
    D --> E[逐图适配提示词]
    B --> F[并行图生图]
    E --> F
    F --> G[去重回填与质检]
    G --> H[交付 ZIP]
```

## 环境要求

- Python 3.10+
- Pillow
- 一个兼容 `POST /images/edits` 的图片编辑服务

```bash
python -m pip install -r requirements.txt
```

## 安装为 Codex Skill

PowerShell：

```powershell
git clone https://github.com/yichen11818/pdd-product-image-replace.git `
  "$env:USERPROFILE\.codex\skills\pdd-product-image-replace"
```

也可以直接让 Codex 从该 GitHub 仓库安装 Skill。安装后可使用类似下面的请求触发：

```text
使用 $pdd-product-image-replace，根据这些产品实拍图和对标主图包生成四套无品牌主图。
```

## 1. 配置 Base URL 和 Key

推荐只在当前终端会话设置环境变量，不要把 Key 写入仓库、提示词或日志。

```powershell
$env:PRODUCT_IMAGE_BASE_URL = "https://your-provider.example/v1"
$env:PRODUCT_IMAGE_API_KEY = "sk-..."
```

`PRODUCT_IMAGE_BASE_URL` 可以填写 API 根路径，例如 `https://host/v1`，也可以直接填写完整的 `https://host/v1/images/edits`。

没有设置 Key 时可使用 `--interactive`，脚本会在终端隐藏输入且不会持久化。

## 2. 生成四向白底产品图

```powershell
python scripts\render_product_set.py four-view `
  --images "产品图01.jpg" "产品图02.jpg" "产品图03.jpg" "产品图04.jpg" `
  --output ".codex-temp\four-view.jpg" `
  --workshop-save
```

默认要求模型输出：

- 正面、左侧 45 度、右侧 45 度、侧面或顶部视角。
- 纯白无缝背景和一致比例。
- 保留产品材质、颜色、结构与真实尺寸关系。
- 去除手、环境、标签、Logo、包装、文字和水印。

可通过 `--prompt-file` 提供产品专用提示词。四向图必须人工检查，确认产品身份准确后再用于批量替换。

## 3. 建立模板计划与适配提示词

输入可以是一个或多个目录、图片或 ZIP：

```powershell
python scripts\render_product_set.py plan `
  --templates "对标商品A.zip" "对标商品B.zip" `
  --output ".codex-temp\plan" `
  --prompts ".codex-temp\plan\prompts.json"
```

生成内容：

```text
.codex-temp/plan/
├── template-contact-sheet.jpg  # 对标图总览
├── template-index.json         # 路径、模板 ID 与 SHA-256
└── prompts.json                # 默认提示词和逐图覆盖项
```

`prompts.json` 使用模板 ID 或 SHA-256 定位提示词：

```json
{
  "default": "通用替换提示词",
  "overrides": {
    "对标商品A/主图01.jpg": "保留浴室安装场景，替换全部胶带，清空品牌信息区……",
    "sha256:模板哈希": "重建为无文字的材质结构展示图……"
  }
}
```

Codex 应查看 `template-contact-sheet.jpg` 和原图后再填写非空 `overrides`。不同场景应分别描述：

- 商品特写：产品数量、角度、层次和摆放关系。
- 安装演示：手部动作、接触面、透视与物理合理性。
- 材质结构：保留通用展示方式，删除原文字、箭头和专有图示。
- 多规格图：仅保留已被产品证据确认的规格，不继承竞品参数。
- 信息区：品牌或强声明区域改为空白版式，避免生成乱码和虚假卖点。

更完整的模板见 [`references/prompting.md`](references/prompting.md)。

## 4. 并行生成与打包

```powershell
python scripts\render_product_set.py batch `
  --templates "对标商品A.zip" "对标商品B.zip" `
  --product-reference ".codex-temp\four-view.jpg" `
  --prompts ".codex-temp\plan\prompts.json" `
  --output ".codex-temp\delivery" `
  --workers 4 `
  --attempts 3 `
  --timeout 900 `
  --workshop-save
```

建议先使用 `--workers 1` 验证新服务，再提高到 3 或 4。不要超过服务商的并发限制。

正式调用前可使用 `--dry-run` 检查模板数量、去重数量、提示词文件和输出路径，不会调用图片接口：

```powershell
python scripts\render_product_set.py batch <其他参数> --dry-run
```

## 输出结构

```text
delivery/
├── deliverables/                 # 按输入套装与原相对路径回填
├── delivery-contact-sheet.jpg    # 全部成图总览
├── manifest.json                 # 每张模板的状态、哈希和输出尺寸
└── product-image-delivery.zip    # 最终交付包
```

## API 兼容约定

请求格式：

- `POST <base_url>/images/edits`
- `multipart/form-data`
- 可重复的 `image` 字段
- `prompt`
- `model`，默认 `gpt-image-2`
- `n=1`
- `size=auto`
- 可选 `X-Workshop-Save: true`

响应支持：

- `data[0].url`
- `data[0].b64_json`

可通过 `--model`、`--size`、`--base-url`、`--api-key-env` 调整服务配置。

## 安全与质量

- Key 只从环境变量或隐藏输入读取，脚本不会写入配置、清单或 ZIP。
- ZIP 解压会校验目标路径，阻止目录穿越。
- 并行使用有上限的线程池，不会无限创建请求。
- 对 408、409、429、5xx、网络错误和超时执行有限重试。
- 模型生成文字不可靠；最终必须检查总览和原尺寸图片。
- 不应继承无法从产品图确认的承重、耐温、长度、兼容性或其他竞品参数。

## License

[MIT](LICENSE)
