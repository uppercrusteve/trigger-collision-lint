---
name: trigger-collision-lint
description: skill 库越装越多时，扫出触发词互抢的描述对和被强势 skill 淹没的弱 skill。要判断新增 skill 会不会顶掉旧的、或给现有库做体检时用。
validated: true
validated_at: 2026-12-11
evidence: test_collision.py
evidence_cmd: python -m unittest discover -s . -t .
---

# trigger-collision-lint

## 什么时候用

- 新加 skill 前后，确认没和已有描述撞车
- 库超过几十个，开始出现「明明有对应 skill 却总不加载」
- 描述被批量改写后回归

## 怎么判

1. `python collision.py --root <skills 目录> --json`
2. `collisions` 里的对，至少改一边：把共享的专有词让给更专的那个，另一些换成自己的领域词
3. `drowned` 里的 skill，优先合并进上位者或补独有触发词

## 误报处理

- 同族 skill（`code-mate-*`）天然高分，`--threshold 0.6` 再跑一遍看还剩什么
- 真需要的双胞胎，加 `--min-shared 5` 把词表交叉太多的放过
- 停用词不够用就改 `STOP_CJK` / `STOP_EN`，别改阈值糊过去

## 别做

- 别只看分数不看 `shared` 明细，`pdf, 表格` 和 `the, with` 是两回事
- 别拿它判质量，它只判撞不撞
