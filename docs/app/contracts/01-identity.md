# 01 · 身份：App 与 Web 同一账号

## 1. 一句话

App 没有自己的注册体系。用户用 Web 的账号密码登录 App，拿到的是**同一个 `user_id`、同一批角色、同一份记忆**。

## 2. 登录流程（App 侧状态机）

```text
BOOT → 读 SecureStore(access/refresh)
  ├─ 有 access && 未过期 → GET /api/app/v1/bootstrap → READY
  ├─ 有 refresh → POST /api/auth/refresh → 重放 bootstrap → READY
  └─ 无 / 失败 → LOGIN
LOGIN → POST /api/auth/login {login, password}
  ├─ 200 → 写 token → bootstrap
  │        ├─ needs_consent:true → CONSENT → POST /api/auth/consent → bootstrap
  │        └─ 否则 READY
  ├─ 401 → 账号或密码错误（不区分哪个错，防枚举）
  ├─ 429 → 显示 retry_after_sec
  └─ 网络失败 → 提示「连不上服务器，请检查网络后重试」
```

## 3. 登录页字段

登录页只保留账号与密码；服务器地址是构建配置（`app.json → extra.apiBase` 或 `EXPO_PUBLIC_API_BASE`），普通用户看不到、也改不了，不提供「测试连接」。

| 字段 | 默认 | 说明 |
|---|---|---|
| `login` | 上次登录的账号（明文缓存，不缓存密码） | 用户名或邮箱 |
| `password` | 空 | 只进内存，不进 SecureStore |
| 记住我 | 开 | 决定是否存 refresh（默认存） |

**不做**：手机号登录、短信验证码、微信 OAuth、游客态。App 的唯一入口就是 Web 账号。

## 4. Token 存储与刷新

| 项 | 值 |
|---|---|
| access_token | `expo-secure-store`，key `agf.access`，随 `exp` 判断，提前 5 分钟刷新 |
| refresh_token | `expo-secure-store`，key `agf.refresh` |
| server_url | `agf.server`（AsyncStorage 可读，便于排查） |
| 刷新 | 单飞（single-flight）：并发 401 只触发一次 refresh，其余请求排队 |
| 刷新失败 | 清 token → LOGIN；**不清本地消息缓存**（离线仍可读历史） |
| 登出 | `POST /api/auth/logout {refresh_token}` → 清 SecureStore → 清内存 store（保留 sqlite 缓存） |

## 5. 设备注册

```http
POST /api/app/v1/devices
Authorization: Bearer <access>
{"device_id":"uuid","platform":"ios|android","push_token":"ExponentPushToken[...]","app_version":"1.0.0","model":"iPhone15,2"}
→ 200 {"registered":true,"server_time":1765...,"device_count":2}
```

- `device_id` 首次启动生成并持久化（`expo-application` 的 installationId 或自生成 UUID）。
- 多设备各自未读，消息本体一致；服务端按 `device_id` 维护 `last_seen`。
- 卸载/登出前调 `DELETE /api/app/v1/devices/{device_id}`。
- push_token 变更为空时（权限被关）仍然注册，只是不发推送。

## 6. 身份红线

1. App 内**不显示** `role`、`admin`、`权限`、`控制台`。
2. 越权访问他人角色 → 服务端 404 → App 显示「她暂时不在」，不显示 403。
3. App 与 Web 的 token 互不影响（各自 refresh 轮换，服务端按 session 记录）。
4. 改密码后所有 refresh 失效（`bump_token_version`）；App 收到 401 → 回登录页并提示「密码已修改，请重新登录」。
