# Tasks: chat-search-ux-jump-and-grouping

- [x] 1. OpenSpec 规范创建与校验（`openspec validate chat-search-ux-jump-and-grouping --strict`）
- [x] 2. 后端 ES 正文强约束检索、仅正文高亮及默认 `limit=30` 调整（`backend/app/rag/es_service.py`、`backend/app/api/v1/chat.py`）
- [x] 3. 前端 `/chat-desk` 搜索结果按会话分组、单条高亮、居中滚动定位、JSX 安全 `<mark>` 高亮、会话内 `↑/↓` 导航与 `Esc`/`×` 退出（`frontend/src/features/chat-desk/index.tsx`）
- [x] 4. 补充后端仅命中标题不召回回归断言（`backend/tests/test_core_flows.py`）并运行 `pnpm lint && pnpm build`
- [x] 5. 重建后端与前端容器，运行完整 `pytest -v` 校验并清理 PG/ES 测试残留数据
- [x] 6. 浏览器实测 `/chat-desk` 搜索“75%”与“CPS”分组、单条高亮、居中滚动定位、内联高亮、`↑/↓` 跳转及 `Esc`/`×` 退出并查验截图
- [x] 7. 勾选完成并归档 OpenSpec 变更（`openspec archive chat-search-ux-jump-and-grouping --yes && openspec validate --all --strict`）
