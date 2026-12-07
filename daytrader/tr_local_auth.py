"""Memory-only local Trade Republic authentication (Python 3.9+, stdlib).

Protocol and required device headers were checked against trclient commit
3b4892e6883272c8599b05567d8c005a7fdac27d; see licenses/trclient-MIT.txt.
Only authentication/session maintenance and the own-account read are allowed.
There is no credential persistence, arbitrary URL request or trading endpoint.
"""
import base64
import json
import math
import re
import secrets
import ssl
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from email.message import Message
from http.cookiejar import CookieJar

API_HOST = "https://api.traderepublic.com"
USER_AGENT = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/146.0.0.0 Safari/537.36")
COOKIE_NAMES = frozenset(("tr_session", "tr_refresh", "tr_claims", "tr_device", "tr_external_id"))
COOKIE_DOMAINS = frozenset(("traderepublic.com", ".traderepublic.com", "api.traderepublic.com", ".api.traderepublic.com"))
PROCESS = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
MAX_BODY = 2 * 1024 * 1024


class LocalAuthError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise LocalAuthError("REDIRECT_BLOCKED", "HTTP-Weiterleitung abgelehnt; es wird nur der feste Broker-Host angesprochen.")


def _iso(timestamp):
    try:
        return datetime.fromtimestamp(timestamp, timezone.utc).isoformat()
    except (ValueError, OverflowError, OSError, TypeError):
        return None


class LocalSession:
    def __init__(self, requester=None, now=time.time, sleeper=time.sleep, app_version="2.2639.14"):
        if not isinstance(app_version, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,40}", app_version):
            raise LocalAuthError("INVALID_VERSION", "Ungültige Appversionsangabe.")
        self.jar = CookieJar()
        self.now = now
        self.sleeper = sleeper
        self.user_agent = USER_AGENT
        self.authenticated = False
        self._created = now()
        self._last_refresh = None
        self._refresh_count = 0
        self._read_success_count = 0
        self._first_read = self._last_read = None
        self._closed = False
        self._process_id = None
        self._headers = {"User-Agent": USER_AGENT, "X-TR-App-Version": app_version,
                         "X-Tr-Platform": "web-pro", "Accept-Language": "de"}
        device = {"stableDeviceId": secrets.token_hex(64), "browser": "Chrome", "browserVersion": "146.0.0.0",
                  "os": "Linux", "osVersion": "x86_64", "timezone": "Etc/UTC", "timezoneOffset": 0,
                  "screen": "1920x1080x24", "preferredLanguages": ["de"], "numberOfCores": 1}
        self._headers["X-TR-Device-Info"] = base64.b64encode(json.dumps(device).encode()).decode("ascii")
        self._opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=ssl.create_default_context()), _NoRedirect())
        self._requester = requester or self._network_request

    def _allowed(self, method, path):
        if (method, path) in (("POST", "/api/v2/auth/web/login"), ("GET", "/api/v1/auth/web/session"),
                              ("GET", "/api/v2/auth/account")):
            return True
        if not isinstance(self._process_id, str) or not PROCESS.fullmatch(self._process_id):
            return False
        process_path = "/api/v2/auth/web/login/processes/" + self._process_id
        return (method == "GET" and path == process_path or
                method == "POST" and path == process_path + "/authenticator-verification")

    def _cookies(self, path="/", include_expired=False):
        result = []
        for cookie in self.jar:
            if cookie.name not in COOKIE_NAMES or cookie.domain.lower() not in COOKIE_DOMAINS or cookie.secure is not True:
                continue
            if not isinstance(cookie.value, str) or not 1 <= len(cookie.value) <= 8192 or not re.fullmatch(r"[A-Za-z0-9._~+/=-]+", cookie.value):
                continue
            cpath = cookie.path or "/"
            if not (path == cpath or path.startswith(cpath if cpath.endswith("/") else cpath + "/")):
                continue
            if not include_expired and cookie.expires is not None and cookie.expires <= self.now():
                continue
            result.append(cookie)
        return sorted(result, key=lambda c: (-len(c.path or "/"), c.name))

    def _cookie(self, name, include_expired=False):
        cookies = [c for c in self._cookies("/", include_expired) if c.name == name]
        if len(cookies) > 1:
            raise LocalAuthError("AMBIGUOUS_COOKIE", "Mehrdeutiger Sitzungscookie; bitte neu anmelden.")
        return cookies[0] if cookies else None

    def _network_request(self, method, path, payload, headers):
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
        request = urllib.request.Request(API_HOST + path, data=data, headers=headers, method=method)
        try:
            try:
                response = self._opener.open(request, timeout=20)
            except urllib.error.HTTPError as exc:
                response = exc
            with response:
                body = response.read(MAX_BODY + 1)
                if len(body) > MAX_BODY:
                    raise LocalAuthError("BODY_LIMIT", "Broker-Antwort überschreitet die Größenbegrenzung.")
                return response.code, body, response.headers
        except LocalAuthError:
            raise
        except Exception:
            raise LocalAuthError("NETWORK_ERROR", "Sichere Broker-Verbindung fehlgeschlagen; Netzwerk und Zertifikate prüfen.") from None

    def _receive_cookies(self, headers, path):
        if headers is None:
            return
        if not hasattr(headers, "get_all"):
            message = Message()
            for key, value in headers:
                message.add_header(str(key), str(value))
            headers = message
        class Response:
            def info(self):
                return headers
        self.jar.extract_cookies(Response(), urllib.request.Request(API_HOST + path))

    def _request(self, method, path, payload=None):
        if not self._allowed(method, path):
            raise LocalAuthError("REQUEST_DENIED", "Nicht freigegebene Broker-Anfrage abgelehnt.")
        expected = {"phoneNumber", "pin"} if path == "/api/v2/auth/web/login" else {"code"}
        if (method == "GET" and payload is not None or
                method == "POST" and (not isinstance(payload, dict) or set(payload) != expected)):
            raise LocalAuthError("REQUEST_DENIED", "Nicht freigegebene Broker-Anfragedaten abgelehnt.")
        headers = dict(self._headers)
        if payload is not None:
            headers["Content-Type"] = "application/json"
        cookies = self._cookies(path)
        if cookies:
            headers["Cookie"] = "; ".join(c.name + "=" + c.value for c in cookies)
        try:
            status, body, response_headers = self._requester(method, path, payload, headers)
            if not isinstance(status, int) or not 100 <= status <= 599:
                raise LocalAuthError("INVALID_RESPONSE", "Unbekannter Broker-Antwortstatus.")
            if 300 <= status < 400:
                raise LocalAuthError("REDIRECT_BLOCKED", "HTTP-Weiterleitung abgelehnt.")
            self._receive_cookies(response_headers, path)
            if isinstance(body, bytes):
                if len(body) > MAX_BODY:
                    raise LocalAuthError("BODY_LIMIT", "Broker-Antwort überschreitet die Größenbegrenzung.")
                try:
                    body = json.loads(body) if body.strip() else {}
                except (ValueError, UnicodeError):
                    body = {}
            if status >= 400:
                error_code = None
                if isinstance(body, dict):
                    errors = body.get("errors")
                    if isinstance(errors, list) and errors and isinstance(errors[0], dict):
                        error_code = errors[0].get("errorCode")
                    error_code = error_code or body.get("errorCode")
                if status in (401, 403):
                    self.jar.clear()
                    self.authenticated = False
                    raise LocalAuthError("SESSION_EXPIRED", "Sitzung abgelaufen oder Anmeldung abgelehnt; lokal erneut anmelden.")
                if status == 426 or error_code == "CLIENT_VERSION_OUTDATED":
                    raise LocalAuthError("CLIENT_VERSION_OUTDATED", "Broker verlangt eine neuere Appversion; Verbindung bleibt beendet.")
                if status == 429 or error_code == "TOO_MANY_REQUESTS":
                    raise LocalAuthError("RATE_LIMITED", "Broker begrenzt die Anmeldeversuche; bitte warten.")
                if error_code == "VALIDATION_CODE_INVALID":
                    raise LocalAuthError("INVALID_2FA_CODE", "Zweiter Faktor wurde abgelehnt; keine automatische Wiederholung.")
                raise LocalAuthError("BROKER_REJECTED", "Broker hat die Anfrage abgelehnt; kein automatischer Ausweichweg.")
            if not isinstance(body, dict):
                raise LocalAuthError("INVALID_RESPONSE", "Unbekanntes Broker-Antwortformat.")
            return body
        except LocalAuthError:
            raise
        except Exception:
            raise LocalAuthError("REQUEST_FAILED", "Broker-Anfrage konnte nicht sicher verarbeitet werden.") from None

    def _deadline(self, process, started, countdown):
        candidate = process.get("expiresAt")
        try:
            if isinstance(candidate, (int, float)) and not isinstance(candidate, bool) and math.isfinite(candidate):
                deadline = candidate / 1000 if candidate > 1e11 else candidate
            elif isinstance(candidate, str):
                canonical = re.sub(r"([+-][0-9]{2})([0-9]{2})$", r"\1:\2", candidate.replace("Z", "+00:00"))
                parsed = datetime.fromisoformat(canonical)
                if parsed.tzinfo is None:
                    raise ValueError()
                deadline = parsed.timestamp()
            else:
                seconds = float(countdown) if countdown is not None else 120
                if not math.isfinite(seconds):
                    raise ValueError()
                deadline = started + min(max(seconds, 1), 300)
        except (ValueError, TypeError, OverflowError):
            deadline = started + 120
        return min(deadline, started + 300)

    def login(self, phone, pin, prompt_code=None, confirm_app=None):
        self.jar.clear()
        self.authenticated = False
        self._closed = False
        self._process_id = None
        if not isinstance(phone, str):
            raise LocalAuthError("INVALID_PHONE", "Telefonnummer im internationalen Format erforderlich.")
        phone = re.sub(r"[\s()/-]", "", phone)
        if phone.startswith("00"):
            phone = "+" + phone[2:]
        if not re.fullmatch(r"\+[1-9][0-9]{6,14}", phone):
            raise LocalAuthError("INVALID_PHONE", "Telefonnummer im internationalen Format erforderlich.")
        if not isinstance(pin, str) or not pin or len(pin) > 256:
            raise LocalAuthError("INVALID_PIN", "PIN oder Passwort darf nicht leer sein.")
        started = self.now()
        try:
            result = self._request("POST", "/api/v2/auth/web/login", {"phoneNumber": phone, "pin": pin})
            pin = phone = None
            process_id = result.get("processId")
            if not isinstance(process_id, str) or not PROCESS.fullmatch(process_id):
                raise LocalAuthError("INVALID_PROCESS", "Broker hat keinen unterstützten Anmeldeprozess geliefert.")
            self._process_id = process_id
            path = "/api/v2/auth/web/login/processes/" + process_id
            process = self._request("GET", path)
            deadline = self._deadline(process, started, result.get("countdownInSeconds"))
            required = process.get("requiredAction")
            if required not in (None, "AUTHENTICATOR_VERIFICATION"):
                raise LocalAuthError("UNSUPPORTED_2FA", "Broker verlangt einen nicht unterstützten zweiten Faktor; Anmeldung beendet.")
            if required == "AUTHENTICATOR_VERIFICATION":
                if prompt_code is None:
                    raise LocalAuthError("SECOND_FACTOR_REQUIRED", "Authenticator-Code muss lokal eingegeben werden.")
                code = prompt_code("Code aus deiner Authenticator-App: ")
                if not isinstance(code, str) or not re.fullmatch(r"[0-9]{4,8}", code.strip()):
                    raise LocalAuthError("INVALID_2FA_CODE", "Authenticator-Code muss aus vier bis acht Ziffern bestehen.")
                if self.now() >= deadline:
                    raise LocalAuthError("LOGIN_TIMEOUT", "Anmeldefenster abgelaufen; lokal erneut beginnen.")
                self._request("POST", path + "/authenticator-verification", {"code": code.strip()})
                code = None
                process = self._request("GET", path)
            if process.get("status") == "PENDING" and confirm_app is not None:
                confirm_app("Bestätige die Anmeldung in der Trade-Republic-App. Kehre danach hierher zurück und drücke Enter: ")
            for _ in range(151):
                status = process.get("status")
                if process.get("requiredAction") not in (None, "AUTHENTICATOR_VERIFICATION"):
                    raise LocalAuthError("UNSUPPORTED_2FA", "Nicht unterstützter zweiter Faktor; Anmeldung beendet.")
                if status in ("CONFIRMED", "COMPLETED"):
                    break
                if status != "PENDING":
                    raise LocalAuthError("LOGIN_REJECTED", "Anmeldung wurde beendet oder abgelehnt.")
                # First recheck after returning from the TR app: iOS may have
                # suspended this process while the user approved the login.
                process = self._request("GET", path)
                if process.get("status") in ("CONFIRMED", "COMPLETED"):
                    continue
                if self.now() >= deadline:
                    raise LocalAuthError("LOGIN_TIMEOUT", "Anmeldefenster abgelaufen; lokal erneut beginnen.")
                self.sleeper(min(2, max(0, deadline - self.now())))
            else:
                raise LocalAuthError("LOGIN_TIMEOUT", "Anmeldefenster abgelaufen.")
            if self._cookie("tr_session") is None:
                self._refresh()
            if self._cookie("tr_session") is None:
                raise LocalAuthError("SESSION_MISSING", "Bestätigung erhielt keine aktive Sitzung; lokal erneut anmelden.")
            self.authenticated = True
            self._last_refresh = self.now()
            return True
        except LocalAuthError:
            self.jar.clear()
            self.authenticated = False
            raise
        except (KeyboardInterrupt, SystemExit):
            self.jar.clear()
            self.authenticated = False
            raise
        except Exception:
            self.jar.clear()
            self.authenticated = False
            raise LocalAuthError("LOGIN_FAILED", "Lokale Anmeldung konnte nicht abgeschlossen werden.") from None
        finally:
            pin = phone = None
            self._process_id = None

    def _refresh(self):
        if self._cookie("tr_refresh") is None:
            raise LocalAuthError("SESSION_EXPIRED", "Kein aktiver Erneuerungscookie; lokal erneut anmelden.")
        self._request("GET", "/api/v1/auth/web/session")
        if self._cookie("tr_session") is None:
            self.jar.clear()
            self.authenticated = False
            raise LocalAuthError("SESSION_MISSING", "Sitzungserneuerung lieferte keine aktive Sitzung.")
        self._last_refresh = self.now()
        self._refresh_count += 1

    def ensure_fresh(self, force=False):
        if self._closed or not self.authenticated:
            raise LocalAuthError("NOT_AUTHENTICATED", "Zuerst lokal anmelden.")
        cookie = self._cookie("tr_session")
        near_expiry = cookie is not None and cookie.expires is not None and cookie.expires <= self.now() + 60
        if force or cookie is None or self._last_refresh is None or self.now() - self._last_refresh >= 240 or near_expiry:
            self._refresh()
        return True

    def account_number(self):
        self.ensure_fresh()
        result = self._request("GET", "/api/v2/auth/account")
        account = result.get("securitiesAccountNumber")
        if not isinstance(account, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", account):
            raise LocalAuthError("ACCOUNT_MISSING", "Eigenes Depot konnte nicht eindeutig erkannt werden.")
        self.record_read_success()
        return account

    def cookie_header(self):
        self.ensure_fresh()
        return "; ".join(c.name + "=" + c.value for c in self._cookies("/"))

    def record_read_success(self):
        now = self.now()
        self._read_success_count += 1
        if self._first_read is None:
            self._first_read = now
        self._last_read = now

    def session_info(self):
        session = self._cookie("tr_session", include_expired=True)
        refresh = self._cookie("tr_refresh", include_expired=True)
        jwt_exp = None
        if session is not None and session.value.count(".") == 2:
            try:
                part = session.value.split(".")[1]
                decoded = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
                hint = decoded.get("exp") if isinstance(decoded, dict) else None
                if isinstance(hint, (int, float)) and not isinstance(hint, bool) and math.isfinite(hint):
                    jwt_exp = _iso(hint)
            except Exception:
                pass
        return {"authenticated": self.authenticated, "session_cookie_present": self._cookie("tr_session") is not None,
                "session_cookie_expires_at": _iso(session.expires) if session is not None else None,
                "refresh_cookie_expires_at": _iso(refresh.expires) if refresh is not None else None,
                "jwt_exp_hint": jwt_exp, "jwt_exp_hint_note": "Unverifiziert aus JWT gelesen; keine garantierte Sitzungsdauer.",
                "refresh_count": self._refresh_count, "read_success_count": self._read_success_count,
                "first_read_at": _iso(self._first_read), "last_read_at": _iso(self._last_read),
                "observed_read_duration_seconds": max(0, self._last_read - self._first_read) if self._first_read is not None else 0,
                "observed_seconds": max(0, self.now() - self._created),
                "note": "Nur lokal beobachtete Dauer; erneute 2FA kann jederzeit nötig sein. Keine Broker-Zugangsdaten gespeichert."}

    def close(self):
        self.jar.clear()
        self.authenticated = False
        self._process_id = None
        self._closed = True
