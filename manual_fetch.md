# AlphaXiv 手动抓取备用方案

## 当自动脚本失败时使用

### 方法1: 使用 Codex 或 Claude 手动抓取

```
对 Codex/Claude 说: "从 https://www.alphaxiv.org/ 获取今天的 Top 10 论文,并按照 .claude/commands/alphaxiv-deep-read.md 生成深度解读"
```

### 方法2: 使用代理

如果网络被限制,修改 fetch_alphaxiv.py:

```python
# 在 requests.get() 中添加代理
proxies = {
    'http': 'http://your_proxy:port',
    'https': 'http://your_proxy:port',
}
response = requests.get(ALPHAXIV_URL, headers=headers, proxies=proxies, timeout=30)
```

### 方法3: 延长超时时间

```python
# 将 timeout 从 30 秒增加到 60 秒
response = requests.get(ALPHAXIV_URL, headers=headers, timeout=60)
```

### 方法4: 检查DNS

```bash
# 清除 DNS 缓存 (macOS)
sudo dscacheutil -flushcache
sudo killall -HUP mDNSResponder

# 测试 DNS 解析
nslookup www.alphaxiv.org
```

### 方法5: 检查系统代理设置

```bash
# 查看系统代理设置
scutil --proxy

# 临时禁用代理
unset http_proxy https_proxy HTTP_PROXY HTTPS_PROXY
```

## 错误类型对照

| 错误信息 | 可能原因 | 解决方案 |
|---------|---------|---------|
| ERR_CONNECTION_REFUSED | 服务器拒绝连接 | 检查网络、使用代理、延长超时 |
| Connection timeout | 网络延迟高 | 增加 timeout 参数 |
| SSL Certificate error | SSL证书问题 | 添加 verify=False (不推荐) |
| DNS resolution failed | DNS解析失败 | 清除DNS缓存、更换DNS |

## 最后手段: 完全手动模式

如果所有自动化都失败,可以:
1. 手动访问 https://www.alphaxiv.org/
2. 复制论文列表
3. 对 Codex/Claude 说: "这是今天的论文列表: [粘贴列表],请生成深度解读"
