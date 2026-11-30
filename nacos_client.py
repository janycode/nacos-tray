"""
nacos_client.py - Nacos 3.x Open API Client
"""
import urllib.request
import urllib.parse
import urllib.error
import json
import time
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed

_LOG_ENABLED = True
_MAX_RETRY = 2
_INSTANCE_WORKERS = 8
_REQUEST_INTERVAL = 0.3


def log(msg):
    if not _LOG_ENABLED:
        return
    timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
    print(f"[Nacos {timestamp}] {msg}")


def set_log_enabled(enabled):
    global _LOG_ENABLED
    _LOG_ENABLED = enabled


class NacosClient:
    def __init__(self, ip, port=8848, username="nacos", password="nacos", namespace="",
                 cluster_name="ShenZhen", context_path=""):
        self.ip = ip
        self.port = port
        self.username = username
        self.password = password
        self.namespace = namespace
        self.cluster_name = cluster_name
        context_path = (context_path or "").strip()
        context = "/" + context_path.strip("/") if context_path else ""
        self.base_url = f"http://{ip}:{port}{context}/v3"
        self._base_urls = [self.base_url]
        if not context:
            self._base_urls.append(f"http://{ip}:{port}/nacos/v3")
        self.api_prefix = "/admin/ns"
        self.token = None
        self.token_expire_time = 0
        self._request_lock = threading.Lock()
        self._last_request_time = 0.0

    def is_token_valid(self):
        return self.token is not None and time.time() < self.token_expire_time

    def login(self):
        data = urllib.parse.urlencode({
            "username": self.username,
            "password": self.password
        }).encode("utf-8")
        last_error = None
        for index, base_url in enumerate(self._base_urls):
            has_next = index + 1 < len(self._base_urls)
            self.base_url = base_url
            url = f"{self.base_url}/auth/user/login"
            log(f"Logging in to {url}")
            req = urllib.request.Request(url, data=data, method="POST")
            req.add_header("Content-Type", "application/x-www-form-urlencoded")
            try:
                with urllib.request.urlopen(req, timeout=10) as resp:
                    result = json.loads(resp.read().decode("utf-8"))
                token = result.get("accessToken", "")
                if not token:
                    last_error = ValueError("login response did not include accessToken")
                    if has_next:
                        continue
                    break
                expire_seconds = result.get("tokenTtl", 1200)
                self.token = token
                self.token_expire_time = time.time() + int(expire_seconds)
                log(f"Login succeeded (TTL: {expire_seconds}s)")
                return True
            except urllib.error.HTTPError as e:
                last_error = e
                e.close()
                # 只有 404（该部署没有这个 v3 路径）才值得尝试下一个候选地址；
                # 其他 HTTP 错误重试只会让用户多等一轮。
                if e.code == 404 and has_next:
                    continue
                break
            except Exception as e:
                # 断网/超时等错误与地址前缀无关，立即停止，避免双倍等待
                last_error = e
                break
        log(f"Login failed: {last_error}")
        self.base_url = self._base_urls[0]
        self.token = None
        self.token_expire_time = 0
        return False

    def ensure_login(self):
        if not self.is_token_valid():
            log("Token expired or missing, re-logging in...")
            return self.login()
        return True

    def _add_auth(self, req):
        if self.token:
            req.add_header("accessToken", self.token)
            req.add_header("authorization", f"Bearer {self.token}")

    def _request(self, method, path, params=None, data=None, content_type=None,
                 _retry_count=0, _retry_server_error=True):
        url = f"{self.base_url}{path}"
        if params:
            url += "?" + urllib.parse.urlencode(params)
        body = None
        if data is not None:
            if isinstance(data, dict):
                body = json.dumps(data).encode("utf-8")
            elif isinstance(data, str):
                body = data.encode("utf-8")
            elif isinstance(data, bytes):
                body = data
            else:
                body = str(data).encode("utf-8")

        log(f"REQUEST: {method} {url}")
        if params:
            log(f"  Params: {json.dumps(params, ensure_ascii=False)}")
        if body:
            body_str = body.decode("utf-8", errors="replace")[:500]
            log(f"  Body: {body_str}")

        req = urllib.request.Request(url, data=body, method=method)
        self._add_auth(req)
        if content_type:
            req.add_header("Content-Type", content_type)
        log("  Auth header attached" if self.token else "  Auth header missing")

        with self._request_lock:
            elapsed = time.time() - self._last_request_time
            if elapsed < _REQUEST_INTERVAL:
                time.sleep(_REQUEST_INTERVAL - elapsed)
            self._last_request_time = time.time()

        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                resp_body = resp.read().decode("utf-8")
                log(f"RESPONSE: status={resp.status}")
                log(f"  Body: {resp_body[:1000]}")
                return json.loads(resp_body)
        except urllib.error.HTTPError as e:
            error_body = ""
            try:
                error_body = e.read().decode("utf-8")
            except:
                pass
            log(f"HTTP Error {e.code}: {error_body[:500]}")
            retryable = e.code in (401, 403) or (
                e.code == 500 and _retry_server_error)
            if retryable and _retry_count < _MAX_RETRY:
                log(f"Re-logging in and retrying... (attempt {_retry_count + 1}/{_MAX_RETRY})")
                self.token = None
                if self.login():
                    return self._request(
                        method, path, params, data, content_type,
                        _retry_count + 1, _retry_server_error)
            raise
        except Exception:
            raise

    def get_service_list(self, page_no=1, page_size=100):
        log("=== Getting service list ===")
        params = {
            "pageNo": page_no,
            "pageSize": page_size,
            "ignoreEmptyService": "true",
            "withInstances": "false",
            "serviceNameParam": "",
            "groupNameParam": ""
        }
        if self.namespace:
            params["namespaceId"] = self.namespace
        try:
            return self._request("GET", self.api_prefix + "/service/list",
                                 params=params, _retry_server_error=False)
        except urllib.error.HTTPError as e:
            if self.api_prefix != "/admin/ns" or e.code not in (404, 500):
                raise
            log("Admin API unavailable; falling back to console API")
            previous = self.api_prefix
            self.api_prefix = "/console/ns"
            try:
                return self._request(
                    "GET", self.api_prefix + "/service/list",
                    params=params, _retry_server_error=False)
            except Exception:
                self.api_prefix = previous
                raise

    def test_connection(self):
        """登录并读取服务列表，验证实际监控接口和权限。"""
        if not self.ensure_login():
            return {"ok": False, "count": 0, "message": "登录失败，请检查账号密码"}
        try:
            payload = self.get_service_list(page_size=1)
        except Exception as exc:
            return {"ok": False, "count": 0, "message": str(exc)}
        page = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(page, dict):
            return {"ok": True, "count": 0, "message": ""}
        items = page.get("pageItems") or []
        total = page.get("totalCount")
        try:
            count = int(total)
        except (TypeError, ValueError):
            count = len(items)
        return {"ok": True, "count": count, "message": ""}

    def get_instance_list(self, service_name, group_name="DEFAULT_GROUP", cluster_name=None):
        if cluster_name is None:
            cluster_name = self.cluster_name
        log(f"=== Getting instances for {service_name} ===")
        params = {
            "serviceName": service_name,
            "groupName": group_name,
            "clusterName": cluster_name,
            "pageSize": 100,
            "pageNo": 1
        }
        if self.namespace:
            params["namespaceId"] = self.namespace
        return self._request("GET", self.api_prefix + "/instance/list",
                             params=params)

    def update_instance_status(self, service_name, ip, port, enabled=True,
                              cluster_name=None, group_name="DEFAULT_GROUP",
                              ephemeral=True, weight=1, metadata=None):
        if cluster_name is None:
            cluster_name = self.cluster_name
        log(f"=== Updating instance status: {service_name} {ip}:{port} enabled={enabled} ===")
        params = {
            "serviceName": service_name,
            "clusterName": cluster_name,
            "groupName": group_name,
            "ip": ip,
            "port": port,
            "ephemeral": str(ephemeral).lower(),
            "weight": weight,
            "enabled": str(enabled).lower(),
        }
        if metadata:
            params["metadata"] = metadata
        if self.namespace:
            params["namespaceId"] = self.namespace
        body = urllib.parse.urlencode(params).encode("utf-8")
        return self._request("PUT", self.api_prefix + "/instance", data=body,
                           content_type="application/x-www-form-urlencoded")

    def get_all_services_with_status(self):
        log("=== Getting all services with status ===")
        service_list_data = self.get_service_list(page_size=500)
        service_data = service_list_data.get("data", {})
        services = service_data.get("pageItems", []) if isinstance(service_data, dict) else []
        log(f"Found {len(services)} services")
        result = []
        if not services:
            return result

        def _fetch_instances(item):
            service_name = item.get("name", "")
            try:
                instance_data = self.get_instance_list(service_name)
                instance_payload = instance_data.get("data", [])
                if isinstance(instance_payload, dict):
                    hosts = instance_payload.get("pageItems", [])
                elif isinstance(instance_payload, list):
                    hosts = instance_payload
                else:
                    hosts = []
                log(f"  {service_name}: {len(hosts)} instances")
                partial = []
                for host in hosts:
                    partial.append({
                        "service_name": service_name,
                        "ip": host.get("ip", ""),
                        "port": host.get("port", 0),
                        "enabled": host.get("enabled", True),
                        "healthy": host.get("healthy", True),
                        "online": host.get("enabled", True) and host.get("healthy", True),
                        "weight": host.get("weight", 1),
                        "cluster_name": host.get("clusterName", ""),
                        "ephemeral": host.get("ephemeral", None),
                        "metadata": host.get("metadata") or {},
                    })
                return partial
            except Exception as e:
                print(f"Get {service_name} instances failed: {e}")
                return None

        failed = 0
        with ThreadPoolExecutor(max_workers=min(_INSTANCE_WORKERS, len(services))) as executor:
            futures = {executor.submit(_fetch_instances, item): item for item in services}
            for future in as_completed(futures):
                partial = future.result()
                if partial is None:
                    failed += 1
                else:
                    result.extend(partial)

        if failed == len(services):
            raise RuntimeError("All Nacos instance list requests failed")
        if failed:
            log(f"Warning: {failed}/{len(services)} instance list requests failed")
        log(f"Total: {len(result)} instances")
        return result