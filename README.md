# silkreel · 缫丝煮茧纤度封存与丝绞发运台

所属领域：**其它垂类** · 子方向：缫丝·煮茧纤度封存与丝绞发运

## 技术栈

- FastAPI + Vue 3（CDN 静态多页）+ SQLite
- 单服务 Docker，页面与 API 同端口 **13340**
- 环境变量 `SILKREEL_DB`（默认 `/data/silkreel.db`）

## 一键起栈

```bash
docker compose up -d --build
```

浏览器打开 http://localhost:13340/

## 本机开发

```bash
pip install -r requirements.txt
set SILKREEL_DB=data/silkreel.db
uvicorn app:app --reload --port 13340
pytest -q
```

## 账号

| 工号 | 口令 | 角色 |
|------|------|------|
| reeler | silk-demo | 缫丝工（可写） |
| viewer | silk-demo | 巡台（只读） |

## 主链路

茧批分拣锁定 → 煮茧场次 → 纤度曲线封存 → 落丝筒管 → 抱合/切断检 → 丝绞入库 → 出库扣绞余长

不变量：未锁定茧批禁止开煮茧；未封存纤度曲线禁止正式抱合检出证；无合格正式检禁止出库扣余长。

外置纤度仪（`denier_stub`）与煮茧槽温（`bath_stub`）为空桩，须在「外设空桩」页联机后方可开场或纤度仪写点。