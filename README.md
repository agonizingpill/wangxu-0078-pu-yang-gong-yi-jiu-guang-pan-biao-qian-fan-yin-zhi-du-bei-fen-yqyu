# 谱扬 · 公益旧光盘标签反印和只读备份校勘

潮桥社区影像室由一位档案主管和三名归档志愿者维护。以往在 `潮桥旧盘卡片.csv` 写盘号、标签照片和授权，把读回摘要留在另一份登记里。反印标签、同色不同盘与错配授权会使备份出库记录失真。谱扬比对合成光学指纹、实物盘环、归档许可与独立声明的摘要，向档案接收方签发绑定读回内容的清单。演示仅存合成特征、摘要和凭证号。

## 启动

```bash
cp .env.example .env
docker compose up -d --build --wait
docker compose exec -T backend python -m scripts.seed_demo
docker compose port gateway 80
```

Nginx、FastAPI、Python worker、PostgreSQL、Redis 五服务。宿主端口见 `.env.example`。API 定义在 `/openapi.json`。本地安装后端依赖，配置 `PROJECT_ID`、`DATABASE_URL`、`REDIS_URL`、`JWT_SECRET`，再启动 `uvicorn main:app` 与 `python -m core.queue_worker`。业务在 `backend/domain/`，约束在 `backend/migrations/`。MIT License。

主管 `admin / admin-wangxu-demo` 登记授权、独立签清单。志愿者 `operator / operator-wangxu-demo` 录光学标签、反面实物及只读回执。观察员 `viewer / viewer-wangxu-demo` 查询。访问领域接口前从 `/auth/login` 获取 JWT。seed 提供三张合成光盘及三种许可。

## 当班

1. 08:45 查 `DISC-TIDE` 的许可、标签原型及声明摘要。
2. 09:00 登反印图样的感知哈希和六个测量地标。
3. 09:15 运行只比对标记的近邻校勘，区分正/反与同色异盘。
4. 09:30 核验盘面背面 `RING-TIDE` 实物号。
5. 10:00 录离线只读回执及确切摘要。没有反面、标签不匹配、不可归档许可、或摘要错时拒绝。
6. 10:30 由独立主管签发绑定实物和摘要的清单。
7. 10:45 观察者复核签单指纹。

64 位汉明距离占 65%，六地标平均差占 35%，比较每盘原型和镜像，接受距离不超 0.20 且最佳与次佳至少相差 0.055。镜像行反转并逆序到位，枚举 `face`/`mirrored` 对应 `label_metric.py` 和模型迁移。授权枚举在 `catalog.py`。SHA-256 精确匹配独立于光学近似，仅当读回和许可证据齐全才签。

## 样板更正

原型录入错误时由主管核对实物后更正，不由操作员自行修改：

```bash
curl -X PUT "$API/accessions/DISC-TIDE/prototype" -H "Authorization: Bearer $ADMIN_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"prototype_hex":"...","radial_landmarks":[...],"correction_note":"按实物更正"}'
```

- 每次更正（以及新增盘）推进 `label_catalog_state` 的目录级代次，并记入 `label_catalog_changes`，保留更正前后的完整库存摘要。一张盘改样板会影响所有盘的近邻判读，因此旧目视判读不分盘一律过期。
- 过期判读保留在原表但代次落后；重算时把旧判读归档进 `label_prediction_history`，再按新样板重判，仍区分 `face`/`mirrored` 与同色异盘。
- 签单时先锁定目录代次，只接受与该代次一致的判读；晚到的旧回执若重算仍认准原盘可继续沿用只读回执，否则拒绝。重算未完成前暂停签发。
- 已签清单不可改写：`prediction_evidence` 冻结签单当时的判读、候选、距离、占优差与 `catalog_generation`，`catalog_generation` 同时写入清单行，供事后按原样核查。

相关接口：`PUT|POST /accessions/{code}/prototype`、`GET /accessions/{code}/catalog-changes`、`GET /labels/{code}/prediction-history`。

