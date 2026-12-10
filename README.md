# trigger-collision-lint

skill 越装越多之后，先坏的不是能力，是装载：三个 skill 的 description 都在喊「pdf 表格」，模型每次只能挑一个。这个检查器把触发词重叠算成分数，并列出被强势 skill 盖住的弱 skill。

## 做什么

扫一棵 skill 树，只读每个 `SKILL.md` 的 frontmatter `description` 与 `name`，产出两样东西：

- **互抢对**：两个 skill 的描述高度重叠，同时命中就会有装载位竞争。分数是 IDF 加权后的对称包含度，默认 0.45 以上、且至少共享 3 个 token 才报。
- **被淹没榜**：某个 skill 的高权重触发词，大部分都落在另一个确有重叠的更强 skill 手里。注意先把「上位者」限定为跟它有实质重叠（≥0.3）的 skill，否则长描述什么词都有，会把所有短描述判成被淹没。

分词对中文和英文分别处理：英文取 3 字符以上词干并过停用词，中文取 2-gram 与 3-gram 并过中文停用词。skill 名按 `-` 切开，命中同一音节额外加 0.15。

IDF 是这套东西的关键。`workflow` 这种每个 skill 都有的词，权重会自动掉下去；只有 `heygen`、`mermaid` 这类专有词才带得动分数。

阈值全部可调，误报多就抬 `--threshold`，少报就降 `--min-shared`。

## 怎么跑

```bash
# 先干看，不阻塞
python collision.py --root path/to/skills

# 机器读
python collision.py --root path/to/skills --json

# 收窄：只报硬撞车
python collision.py --root path/to/skills --threshold 0.6 --min-shared 5

# 把「有文件被跳过」也当失败
python collision.py --root path/to/skills --strict
```

输出示例：

```
扫了 2 个 skill（阈值 0.45，最少共享 3 词，上位者门限 0.30）

## 互抢装载位 1 对
- pdf-extract <-> pdf-table-pull  0.48
  共享: csv, pdf, 元格, 单元, 单元格, 取表, 取表格, 合并

## 被淹没 0 个
（无）
```

退出码：没有互抢对为 `0`，有互抢对为 `1`，参数错误为 `2`。所以 `collision.py || 修描述` 就能直接挂进 CI。

`--root` 必给相对路径或绝对路径都行，目录里可以有多层，所有 `SKILL.md` 都会被扫到。

测试：

```bash
python -m unittest discover -s . -t .
```

41 条用例，覆盖中英分词、停用词、IDF 去权、阈值与最少共享边界、JSON 结构、顺序确定性、CRLF、折行与引号描述、重复 name、`--strict`、淹没的正反例、以及 `fixtures/` 正反两组端到端。

在一份 341 个 skill 的本地库上实跑：52 对互抢、13 个被淹没、4 个跳过。头几条是 `archify <-> beautiful-mermaid`、`ai-video-gen <-> video`，人工核对都是真撞车。

## 上游

借鉴 `K-Dense-AI/scientific-agent-skills`（MIT）按学科切包、让 skill 名自带边界的做法，以及 `forcedotcom/sf-skills`（license 未知）用官方域模型限定包的重叠面。两家都只借思路，没搬代码。逐条对照见 `upstream.md`。

## 许可

本目录 MIT，见 `LICENSE`。上游是 MIT 与 unknown，代码全部重写，不附上游 LICENSE 文件；署名在 `upstream.md`。

## 原创

上游只做到「切分时尽量别撞」，命名粗了、描述改了都没人知道；我们把它变成可量化、可回归的门槛——IDF 去权、最少共享词、上位者重叠门限、退出码，撞了就能在 CI 里红。
