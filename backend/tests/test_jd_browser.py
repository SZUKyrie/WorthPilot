"""JD browser-authorized fallback (PRD F5) — offline tests.

No browser is launched and no network request is made: a fake driver returns
constructed HTML pages, and a fake clock records the low-frequency waits.
"""

import subprocess
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from worthpilot import jd_browser, jd_fallback
from worthpilot.adapters import SourceError
from worthpilot.chat import handle_message
from worthpilot.consent import EXPLANATION_VERSION, explanation_for
from worthpilot.jd_browser import (
    JD_HOME_URL,
    ChromeProfileDriver,
    JdBrowserAdapter,
    JdBrowserConfig,
    is_allowed_jd_url,
    jd_search_url,
    page_has_risk_control,
    page_is_logged_in,
    page_requires_login,
    parse_search_html,
)

LOGIN_PAGE = "<html><body><div>请登录 手机扫码登录</div></body></html>"
RISK_PAGE = "<html><body><div>安全验证：访问过于频繁，请稍后再试</div></body></html>"
HOME_LOGGED_IN = "<html><body><a>退出登录</a></body></html>"
HOME_LOGGED_OUT = "<html><body><span>你好，请登录</span><a>免费注册</a></body></html>"
JD_SHOPPING_MESSAGES = ["我想买一台笔记本", "用来写代码", "预算6000元", "京东", "只算商品价格"]


def search_html(rows=None):
    rows = (
        [
            ("100012345678", "联想 小新 Pro 14 轻薄本 32GB 1TB", "5999.00"),
            ("100012345679", "戴尔 灵越 14 办公笔记本 16GB 512GB", "4999.50"),
        ]
        if rows is None
        else rows
    )
    items = "".join(
        '<li class="gl-item" data-sku="' + sku + '">'
        '<div class="p-img"><a href="//item.jd.com/' + sku + '.html"><img src="x.jpg"></a></div>'
        '<div class="p-name"><a href="//item.jd.com/' + sku + '.html"><em>' + title + "</em></a>"
        "</div>"
        '<div class="p-price"><strong><em>¥</em><i>' + price + "</i></strong>"
        "<del>¥6999.00</del></div>"
        '<div class="p-shop">离线构造店铺</div></li>'
        for sku, title, price in rows
    )
    return '<!doctype html><html><body><ul class="gl-warp">' + items + "</ul></body></html>"


class FakeDriver:
    def __init__(self, pages=None, login_ok=True):
        self.pages = dict(pages or {})
        self.login_ok = login_ok
        self.fetched = []
        self.login_windows = 0

    def fetch(self, url):
        self.fetched.append(url)
        page = self.pages.get(url)
        if isinstance(page, Exception):
            raise page
        if page is None:
            raise AssertionError("unexpected browser URL: " + url)
        return page

    def open_login(self):
        self.login_windows += 1
        return self.login_ok


class FakeClock:
    def __init__(self):
        self.now = 0.0
        self.slept = []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds


def browser_config(tmp_path, **changes):
    return JdBrowserConfig(
        enabled=True, profile_dir=Path(tmp_path) / "jd-browser-profile", **changes
    )


def make_adapter(config, driver, clock):
    return JdBrowserAdapter(
        config, driver, clock=clock, sleep=clock.sleep, jitter=lambda low, high: 0.0
    )


def jd_live_settings(settings, **changes):
    return settings.model_copy(
        update={"data_mode": "live", "live_source": "jd", "allow_jd_browser_calls": True} | changes
    )


def jd_request_from(shopping_request):
    return shopping_request.model_copy(update={"market": "JD_CN", "currency": "CNY"})


@pytest.fixture
def jd_request(shopping_request):
    return jd_request_from(shopping_request)


def complete_jd_shopping(repository, settings, session_id):
    result = None
    for message in JD_SHOPPING_MESSAGES:
        result = handle_message(repository, settings, session_id, message)
    return result


def test_search_url_and_allowlist_are_limited_to_jd_mainland_pages():
    assert (
        jd_search_url("笔记本电脑")
        == "https://search.jd.com/Search?keyword=%E7%AC%94%E8%AE%B0%E6%9C%AC%E7%94%B5%E8%84%91"
    )
    assert is_allowed_jd_url(JD_HOME_URL)
    assert is_allowed_jd_url(jd_search_url("laptop"))
    for url in [
        "http://www.jd.com/",
        "https://evil.com/",
        "https://www.jd.com.evil.com/",
        "https://user:pass@www.jd.com/",
        "https://www.jd.com:8443/",
        "https://item.jd.com/100012345678.html",
        "javascript:alert(1)",
    ]:
        assert not is_allowed_jd_url(url), url


def test_parse_search_html_extracts_sku_title_price_and_link():
    items = parse_search_html(search_html())
    assert [(item.sku_id, item.title, item.price) for item in items] == [
        ("100012345678", "联想 小新 Pro 14 轻薄本 32GB 1TB", Decimal("5999.00")),
        ("100012345679", "戴尔 灵越 14 办公笔记本 16GB 512GB", Decimal("4999.50")),
    ]
    assert items[0].url == "https://item.jd.com/100012345678.html"


def test_parse_search_html_skips_invalid_rows_and_ignores_del_price():
    html = (
        "<ul>"
        '<li class="gl-item" data-sku="100012345678"><div class="p-name"><em>  重复  标题 </em>'
        '</div><div class="p-price"><strong><em>¥</em><i>5,999.00</i></strong>'
        "<del>¥6999.00</del></div></li>"
        '<li class="gl-item" data-sku="100012345678"><div class="p-name"><em>重复行</em></div>'
        '<div class="p-price"><i>1.00</i></div></li>'
        '<li class="gl-item" data-sku="abc"><div class="p-name"><em>坏 SKU</em></div>'
        '<div class="p-price"><i>10.00</i></div></li>'
        '<li class="gl-item"><div class="p-name"><em>没有 SKU</em></div>'
        '<div class="p-price"><i>10.00</i></div></li>'
        '<li class="gl-item" data-sku="100012345680"><div class="p-name"><em>没有价格</em></div>'
        '<div class="p-price"><i>面议</i></div></li>'
        '<li class="gl-item" data-sku="100012345681"><div class="p-name"><em>零价格</em></div>'
        '<div class="p-price"><i>0.00</i></div></li>'
        '<li class="gl-item" data-sku="100012345682"><div class="p-name"><em>三 位 小 数</em></div>'
        '<div class="p-price"><i>10.123</i></div></li>'
        "</ul>"
    )
    items = parse_search_html(html)
    assert len(items) == 1
    assert items[0].sku_id == "100012345678"
    assert items[0].title == "重复 标题"
    assert items[0].price == Decimal("5999.00")


def test_parse_search_html_uses_full_price_text_when_no_price_element():
    html = (
        '<ul><li class="gl-item" data-sku="100012345678">'
        '<div class="p-name"><em>无 i 标签</em></div>'
        '<div class="p-price"><strong>¥ 4999.00</strong></div></li></ul>'
    )
    items = parse_search_html(html)
    assert [(item.sku_id, item.price) for item in items] == [("100012345678", Decimal("4999.00"))]


def test_page_detection_helpers_cover_risk_login_and_signed_in_pages():
    assert page_has_risk_control(RISK_PAGE)
    assert not page_has_risk_control(search_html())
    assert page_requires_login(LOGIN_PAGE)
    assert page_requires_login(
        '<html><script>location.href="https://passport.jd.com/new/login.aspx"</script></html>'
    )
    assert not page_requires_login(search_html())
    assert page_is_logged_in(HOME_LOGGED_IN)
    assert not page_is_logged_in(HOME_LOGGED_OUT)


def test_browser_config_requires_explicit_enable_and_dedicated_profile(tmp_path):
    assert JdBrowserConfig().blockers()
    assert JdBrowserConfig(profile_dir=tmp_path / "p").blockers()
    ready = JdBrowserConfig(enabled=True, profile_dir=tmp_path / "p")
    assert ready.blockers() == []
    with pytest.raises(ValueError):
        JdBrowserConfig(enabled=True, profile_dir=tmp_path, min_interval_seconds=1.0)
    with pytest.raises(ValueError):
        JdBrowserConfig(enabled=True, profile_dir=tmp_path, cache_ttl_seconds=10.0)


def test_settings_jd_browser_defaults_are_disabled_and_slow(settings):
    config = settings.jd_browser_config()
    assert config.enabled is False
    assert config.blockers()
    assert settings.allow_jd_browser_calls is False
    assert settings.jd_browser_blockers()
    assert config.min_interval_seconds >= 8.0
    assert config.cache_ttl_seconds >= 300.0
    assert config.profile_dir == settings.storage / "jd-browser-profile"


def test_adapter_search_and_details_use_search_page_display_price(tmp_path, jd_request):
    driver = FakeDriver({jd_search_url("笔记本电脑"): search_html()})
    clock = FakeClock()
    adapter = make_adapter(browser_config(tmp_path), driver, clock)
    ids = adapter.search(jd_request)
    assert ids == ["100012345678", "100012345679"]
    assert driver.fetched == [jd_search_url("笔记本电脑")]
    candidate = adapter.details(ids[0])
    assert candidate.candidate_id == "100012345678"
    assert candidate.offer.source == "jd_browser"
    assert candidate.offer.market == "JD_CN"
    assert candidate.offer.currency == "CNY"
    assert candidate.offer.price == Decimal("5999.00")
    assert candidate.offer.url == "https://item.jd.com/100012345678.html"
    assert candidate.offer.source_item_id == "100012345678"
    assert candidate.ram_gb is None and candidate.storage_gb is None and candidate.cpu is None
    assert candidate.condition == "unknown"
    assert "search page display price" in candidate.field_sources["offer.price"]
    assert "not coupon or final price" in candidate.source_excerpts["offer.price"]
    with pytest.raises(SourceError) as error:
        adapter.details("999999999999")
    assert error.value.code == "invalid_arguments"


def test_adapter_throttles_between_requests_and_uses_cache(tmp_path, jd_request):
    laptop_url = jd_search_url("笔记本电脑")
    gaming_url = jd_search_url("游戏本")
    driver = FakeDriver({laptop_url: search_html(), gaming_url: search_html()})
    clock = FakeClock()
    adapter = make_adapter(browser_config(tmp_path), driver, clock)
    adapter.search(jd_request)
    adapter.search(jd_request)
    assert driver.fetched == [laptop_url]
    assert clock.slept == []
    assert adapter.requests == 1
    adapter.search(jd_request, query="游戏本")
    assert driver.fetched == [laptop_url, gaming_url]
    assert clock.slept == [8.0]
    assert adapter.requests == 2
    clock.now += 300
    adapter.search(jd_request, query="游戏本")
    assert len(driver.fetched) == 2
    clock.now += 1
    adapter.search(jd_request, query="游戏本")
    assert len(driver.fetched) == 3


def test_adapter_risk_control_stops_and_backs_off_without_retry(tmp_path, jd_request):
    url = jd_search_url("笔记本电脑")
    driver = FakeDriver({url: RISK_PAGE})
    clock = FakeClock()
    adapter = make_adapter(browser_config(tmp_path), driver, clock)
    with pytest.raises(SourceError) as error:
        adapter.search(jd_request)
    assert error.value.code == "captcha_or_risk_control"
    assert len(driver.fetched) == 1
    with pytest.raises(SourceError) as again:
        adapter.search(jd_request, query="游戏本")
    assert again.value.code == "rate_limited"
    assert len(driver.fetched) == 1
    clock.now += 31
    driver.pages[jd_search_url("游戏本")] = search_html()
    assert adapter.search(jd_request, query="游戏本")
    assert len(driver.fetched) == 2


def test_adapter_login_required_search_page_is_reported_not_bypassed(tmp_path, jd_request):
    driver = FakeDriver({jd_search_url("笔记本电脑"): LOGIN_PAGE})
    adapter = make_adapter(browser_config(tmp_path), driver, FakeClock())
    with pytest.raises(SourceError) as error:
        adapter.search(jd_request)
    assert error.value.code == "login_required"


def test_adapter_login_state_checks_the_jd_homepage(tmp_path):
    driver = FakeDriver({JD_HOME_URL: HOME_LOGGED_IN})
    adapter = make_adapter(browser_config(tmp_path), driver, FakeClock())
    assert adapter.login_state() is True
    driver.pages[JD_HOME_URL] = HOME_LOGGED_OUT
    assert adapter.login_state() is False
    driver.pages[JD_HOME_URL] = RISK_PAGE
    with pytest.raises(SourceError) as error:
        adapter.login_state()
    assert error.value.code == "captcha_or_risk_control"


def test_adapter_rejects_non_jd_requests_and_bad_keywords_locally(
    tmp_path, shopping_request, jd_request
):
    driver = FakeDriver({})
    adapter = make_adapter(browser_config(tmp_path), driver, FakeClock())
    for request in [shopping_request, jd_request.model_copy(update={"currency": "USD"})]:
        with pytest.raises(SourceError) as error:
            adapter.search(request)
        assert error.value.code == "invalid_arguments"
    for keyword in ["", "a" * 201, "x\n", "https://evil.com"]:
        with pytest.raises(SourceError) as error:
            adapter.search(jd_request, query=keyword)
        assert error.value.code == "invalid_arguments"
    assert driver.fetched == []


def test_adapter_without_enabled_config_never_opens_the_browser(tmp_path, jd_request):
    driver = FakeDriver({})
    config = JdBrowserConfig(profile_dir=tmp_path / "p")
    adapter = make_adapter(config, driver, FakeClock())
    with pytest.raises(SourceError) as error:
        adapter.search(jd_request)
    assert error.value.code == "authorization_denied"
    assert driver.fetched == []
    assert adapter.health()["status"] == "blocked"


def test_chrome_driver_rejects_urls_outside_the_allowlist(tmp_path):
    driver = ChromeProfileDriver(browser_config(tmp_path, chrome_path="/bin/echo"))
    with pytest.raises(SourceError) as error:
        driver.fetch("https://evil.com/")
    assert error.value.code == "invalid_arguments"


def test_chrome_driver_uses_dedicated_profile_headless_and_dump_dom(tmp_path, monkeypatch):
    calls = []

    class Result:
        returncode = 0
        stdout = search_html()
        stderr = ""

    def fake_run(args, **kwargs):
        calls.append((args, kwargs))
        return Result()

    monkeypatch.setattr(jd_browser, "find_chrome", lambda explicit: "/opt/chrome")
    monkeypatch.setattr(jd_browser.subprocess, "run", fake_run)
    config = browser_config(tmp_path)
    driver = ChromeProfileDriver(config)
    html = driver.fetch(jd_search_url("笔记本电脑"))
    assert html == search_html()
    args, kwargs = calls[0]
    assert args[0] == "/opt/chrome"
    assert "--dump-dom" in args and args[-1] == jd_search_url("笔记本电脑")
    assert "--headless=new" in args
    assert any(arg.startswith("--user-data-dir=") and str(tmp_path) in arg for arg in args)
    assert kwargs["timeout"] == config.timeout_seconds


def test_chrome_driver_reports_missing_browser_and_timeout(tmp_path, monkeypatch):
    monkeypatch.setattr(jd_browser, "find_chrome", lambda explicit: None)
    config = browser_config(tmp_path)
    driver = ChromeProfileDriver(config)
    with pytest.raises(SourceError) as error:
        driver.fetch(JD_HOME_URL)
    assert error.value.code == "browser_unavailable"
    assert driver.open_login() is False

    def raise_timeout(args, **kwargs):
        raise subprocess.TimeoutExpired("chrome", 30)

    monkeypatch.setattr(jd_browser, "find_chrome", lambda explicit: "/opt/chrome")
    monkeypatch.setattr(jd_browser.subprocess, "run", raise_timeout)
    with pytest.raises(SourceError) as timeout:
        driver.fetch(JD_HOME_URL)
    assert timeout.value.code == "timeout"


def test_chrome_driver_open_login_launches_dedicated_profile_window(tmp_path, monkeypatch):
    launched = []
    monkeypatch.setattr(jd_browser, "find_chrome", lambda explicit: "/opt/chrome")
    monkeypatch.setattr(
        jd_browser.subprocess,
        "Popen",
        lambda args, **kwargs: launched.append((args, kwargs)) or object(),
    )
    driver = ChromeProfileDriver(browser_config(tmp_path))
    assert driver.open_login() is True
    args, kwargs = launched[0]
    assert args[0] == "/opt/chrome"
    assert args[-1] == JD_HOME_URL
    assert any(arg.startswith("--user-data-dir=") and str(tmp_path) in arg for arg in args)
    assert kwargs["start_new_session"] is True


def test_jd_browser_fallback_needed_only_for_live_blocked_jd(
    settings, jd_request, shopping_request
):
    assert jd_fallback.jd_browser_fallback_needed(settings, jd_request) is False
    live = settings.model_copy(update={"data_mode": "live", "live_source": "jd"})
    assert jd_fallback.jd_browser_fallback_needed(live, jd_request) is True
    assert jd_fallback.jd_browser_fallback_needed(live, shopping_request) is False
    official = live.model_copy(
        update={
            "jd_endpoint": "https://api.jd.com/routerjson",
            "jd_app_key": SecretStr("offline-key"),
            "jd_app_secret": SecretStr("offline-secret"),
            "allow_jd_calls": True,
            "jd_access_approved": True,
            "jd_scene2_approved": True,
            "jd_storage_approved": True,
        }
    )
    assert jd_fallback.jd_browser_fallback_needed(official, jd_request) is False


def test_run_jd_browser_search_blocks_without_enabled_config(settings, jd_request, monkeypatch):
    called = []
    monkeypatch.setattr(jd_fallback, "_build_adapter", lambda s: called.append(s))
    scope = {"request": jd_request.model_dump(mode="json")}
    demo = jd_fallback.run_jd_browser_search(settings, scope)
    assert demo["status"] == "blocked" and demo["reason"] == "demo"
    assert "Demo mode" in jd_fallback.jd_browser_reply(demo)
    assert jd_fallback.jd_browser_attempted(demo) is False
    live = settings.model_copy(update={"data_mode": "live", "live_source": "jd"})
    blocked = jd_fallback.run_jd_browser_search(live, scope)
    assert blocked["status"] == "blocked" and blocked["reason"] == "configuration_blocked"
    assert "not enabled" in jd_fallback.jd_browser_reply(blocked)
    assert "no other automated entry" in jd_fallback.jd_browser_reply(blocked)
    assert not called
    assert jd_fallback.jd_browser_attempted(blocked) is False


def test_run_jd_browser_search_rejects_invalid_scope(settings):
    outcome = jd_fallback.run_jd_browser_search(jd_live_settings(settings), {})
    assert outcome["status"] == "failed" and outcome["reason"] == "invalid_scope"
    assert jd_fallback.jd_browser_attempted(outcome) is False


def test_run_jd_browser_search_collects_items_after_consent(settings, jd_request, monkeypatch):
    driver = FakeDriver({jd_search_url("笔记本电脑"): search_html()})
    clock = FakeClock()
    monkeypatch.setattr(
        jd_fallback,
        "_build_adapter",
        lambda s: make_adapter(s.jd_browser_config(), driver, clock),
    )
    outcome = jd_fallback.run_jd_browser_search(
        jd_live_settings(settings), {"request": jd_request.model_dump(mode="json")}
    )
    assert outcome["status"] == "collected"
    assert outcome["query"] == "笔记本电脑"
    assert len(outcome["items"]) == 2
    assert outcome["items"][0]["offer"]["source"] == "jd_browser"
    assert outcome["items"][0]["offer"]["price"] == "5999.00"
    assert outcome["items"][0]["offer"]["url"] == "https://item.jd.com/100012345678.html"
    assert jd_fallback.jd_browser_attempted(outcome) is True
    reply = jd_fallback.jd_browser_reply(outcome)
    assert "search page display prices" in reply
    assert "https://item.jd.com/100012345678.html" in reply
    assert "CNY 5999.00" in reply
    assert "not coupon or final prices" in reply
    assert "specifications are not verified" in reply


def test_run_jd_browser_search_login_required_opens_window_then_resumes(
    settings, jd_request, monkeypatch
):
    url = jd_search_url("笔记本电脑")
    driver = FakeDriver({url: LOGIN_PAGE}, login_ok=True)
    clock = FakeClock()
    monkeypatch.setattr(
        jd_fallback,
        "_build_adapter",
        lambda s: make_adapter(s.jd_browser_config(), driver, clock),
    )
    live = jd_live_settings(settings)
    scope = {"request": jd_request.model_dump(mode="json")}
    outcome = jd_fallback.run_jd_browser_search(live, scope)
    assert outcome["status"] == "login_required"
    assert outcome["login_window_opened"] is True
    assert outcome["items"] == []
    assert driver.login_windows == 1
    reply = jd_fallback.jd_browser_reply(outcome)
    assert "reply yes to continue" in reply
    assert "never handles your password" in reply
    assert jd_fallback.jd_browser_attempted(outcome) is True
    driver.pages[url] = search_html()
    clock.now += 60
    resumed = jd_fallback.run_jd_browser_search(live, scope)
    assert resumed["status"] == "collected"


def test_run_jd_browser_search_login_required_without_window(settings, jd_request, monkeypatch):
    driver = FakeDriver({jd_search_url("笔记本电脑"): LOGIN_PAGE}, login_ok=False)
    monkeypatch.setattr(
        jd_fallback,
        "_build_adapter",
        lambda s: make_adapter(s.jd_browser_config(), driver, FakeClock()),
    )
    outcome = jd_fallback.run_jd_browser_search(
        jd_live_settings(settings), {"request": jd_request.model_dump(mode="json")}
    )
    assert outcome["status"] == "login_required"
    assert outcome["login_window_opened"] is False
    assert "could not be opened" in jd_fallback.jd_browser_reply(outcome)


def test_run_jd_browser_search_stops_on_risk_control(settings, jd_request, monkeypatch):
    driver = FakeDriver({jd_search_url("笔记本电脑"): RISK_PAGE})
    monkeypatch.setattr(
        jd_fallback,
        "_build_adapter",
        lambda s: make_adapter(s.jd_browser_config(), driver, FakeClock()),
    )
    outcome = jd_fallback.run_jd_browser_search(
        jd_live_settings(settings), {"request": jd_request.model_dump(mode="json")}
    )
    assert outcome["status"] == "risk_control"
    assert outcome["items"] == []
    assert len(driver.fetched) == 1
    reply = jd_fallback.jd_browser_reply(outcome)
    assert "never bypasses captcha or risk control" in reply
    assert "No prices are shown" in reply


def test_run_jd_browser_search_reports_parse_failure_without_prices(
    settings, jd_request, monkeypatch
):
    driver = FakeDriver({jd_search_url("笔记本电脑"): "<html><body>changed page</body></html>"})
    monkeypatch.setattr(
        jd_fallback,
        "_build_adapter",
        lambda s: make_adapter(s.jd_browser_config(), driver, FakeClock()),
    )
    outcome = jd_fallback.run_jd_browser_search(
        jd_live_settings(settings), {"request": jd_request.model_dump(mode="json")}
    )
    assert outcome["status"] == "failed"
    assert outcome["reason"] == "parse_error"
    assert "No prices are shown" in jd_fallback.jd_browser_reply(outcome)


def test_jd_browser_consent_explanation_is_specific_and_safe():
    explanation, version = explanation_for("jd_browser_access")
    assert version == EXPLANATION_VERSION
    for needle in [
        "Why:",
        "What happens:",
        "Sign-in:",
        "dedicated browser profile",
        "not your everyday browser",
        "JD mainland",
        "search page display price",
        "not coupon or final price",
        "low-frequency",
        "read-only",
        "captcha",
        "never bypass",
        "no other automated entry",
    ]:
        assert needle in explanation, needle


def test_chat_live_jd_fallback_asks_consent_before_any_browser_use(
    repository, settings, monkeypatch
):
    driver = FakeDriver({jd_search_url("笔记本电脑"): search_html()})
    clock = FakeClock()
    monkeypatch.setattr(
        jd_fallback,
        "_build_adapter",
        lambda s: make_adapter(s.jd_browser_config(), driver, clock),
    )
    live = jd_live_settings(settings)
    session_id = repository.create_session()["id"]
    asked = complete_jd_shopping(repository, live, session_id)
    assert asked["kind"] == "consent_requested"
    assert asked["consent"]["type"] == "jd_browser_access"
    assert asked["consent"]["status"] == "pending"
    assert asked["consent"]["scope"]["request"]["market"] == "JD_CN"
    assert "Why:" in asked["reply"] and "dedicated browser profile" in asked["reply"]
    assert "Please reply yes or no" in asked["reply"]
    assert not driver.fetched and driver.login_windows == 0
    assert repository.session(session_id)["runs"] == []

    allowed = handle_message(repository, live, session_id, "可以")
    assert allowed["kind"] == "consent" and allowed["decision"] == "allow"
    assert allowed["jd_browser"]["status"] == "collected"
    assert "https://item.jd.com/100012345678.html" in allowed["reply"]
    assert driver.fetched == [jd_search_url("笔记本电脑")]
    assert repository.consent(asked["consent"]["id"])["executed_at"] is not None
    assert repository.session(session_id)["runs"] == []


def test_chat_live_jd_fallback_deny_stops_and_uses_no_other_entry(
    repository, settings, monkeypatch
):
    driver = FakeDriver({})
    monkeypatch.setattr(
        jd_fallback,
        "_build_adapter",
        lambda s: make_adapter(s.jd_browser_config(), driver, FakeClock()),
    )
    live = jd_live_settings(settings)
    session_id = repository.create_session()["id"]
    asked = complete_jd_shopping(repository, live, session_id)
    denied = handle_message(repository, live, session_id, "不可以")
    assert denied["kind"] == "consent" and denied["decision"] == "deny"
    assert "jd_browser" not in denied
    assert "no other automated entry" in denied["reply"]
    assert not driver.fetched and driver.login_windows == 0
    assert repository.session(session_id)["runs"] == []
    record = repository.consent(asked["consent"]["id"])
    assert record["status"] == "denied" and record["executed_at"] is None


def test_chat_live_jd_fallback_login_required_then_resume(repository, settings, monkeypatch):
    url = jd_search_url("笔记本电脑")
    driver = FakeDriver({url: LOGIN_PAGE})
    clock = FakeClock()
    monkeypatch.setattr(
        jd_fallback,
        "_build_adapter",
        lambda s: make_adapter(s.jd_browser_config(), driver, clock),
    )
    live = jd_live_settings(settings)
    session_id = repository.create_session()["id"]
    asked = complete_jd_shopping(repository, live, session_id)
    first = handle_message(repository, live, session_id, "可以")
    assert first["jd_browser"]["status"] == "login_required"
    assert driver.login_windows == 1
    assert "reply yes to continue" in first["reply"]
    assert repository.consent(asked["consent"]["id"])["executed_at"] is None

    driver.pages[url] = search_html()
    clock.now += 60
    resumed = handle_message(repository, live, session_id, "继续")
    assert resumed["kind"] == "consent" and resumed["decision"] == "allow"
    assert resumed["jd_browser"]["status"] == "collected"
    assert "https://item.jd.com/100012345678.html" in resumed["reply"]
    assert repository.consent(asked["consent"]["id"])["executed_at"] is not None


def test_chat_live_jd_fallback_login_required_then_deny_revokes_consent(
    repository, settings, monkeypatch
):
    driver = FakeDriver({jd_search_url("笔记本电脑"): LOGIN_PAGE})
    monkeypatch.setattr(
        jd_fallback,
        "_build_adapter",
        lambda s: make_adapter(s.jd_browser_config(), driver, FakeClock()),
    )
    live = jd_live_settings(settings)
    session_id = repository.create_session()["id"]
    asked = complete_jd_shopping(repository, live, session_id)
    first = handle_message(repository, live, session_id, "可以")
    assert first["jd_browser"]["status"] == "login_required"
    fetched = list(driver.fetched)
    stopped = handle_message(repository, live, session_id, "不用了")
    assert stopped["decision"] == "deny"
    assert "stopped" in stopped["reply"]
    assert "no other automated entry" in stopped["reply"]
    assert driver.fetched == fetched and driver.login_windows == 1
    record = repository.consent(asked["consent"]["id"])
    assert record["status"] == "revoked" and record["executed_at"] is None


def test_chat_live_jd_fallback_unrelated_message_keeps_resume_available(
    repository, settings, monkeypatch
):
    driver = FakeDriver({jd_search_url("笔记本电脑"): LOGIN_PAGE})
    monkeypatch.setattr(
        jd_fallback,
        "_build_adapter",
        lambda s: make_adapter(s.jd_browser_config(), driver, FakeClock()),
    )
    live = jd_live_settings(settings)
    session_id = repository.create_session()["id"]
    asked = complete_jd_shopping(repository, live, session_id)
    handle_message(repository, live, session_id, "可以")
    greeting = handle_message(repository, live, session_id, "你好")
    assert greeting["kind"] == "reply"
    record = repository.consent(asked["consent"]["id"])
    assert record["status"] == "granted" and record["executed_at"] is None


def test_chat_live_jd_fallback_disabled_explains_and_never_opens_browser(
    repository, settings, monkeypatch
):
    called = []
    monkeypatch.setattr(jd_fallback, "_build_adapter", lambda s: called.append(s))
    live = settings.model_copy(update={"data_mode": "live", "live_source": "jd"})
    session_id = repository.create_session()["id"]
    asked = complete_jd_shopping(repository, live, session_id)
    assert asked["kind"] == "consent_requested"
    allowed = handle_message(repository, live, session_id, "可以")
    assert allowed["jd_browser"]["status"] == "blocked"
    assert allowed["jd_browser"]["reason"] == "configuration_blocked"
    assert "not enabled" in allowed["reply"]
    assert not called
    assert repository.consent(asked["consent"]["id"])["executed_at"] is None
    assert repository.session(session_id)["runs"] == []


def test_demo_mode_jd_chat_keeps_existing_queued_run_behaviour(repository, settings):
    session_id = repository.create_session()["id"]
    created = complete_jd_shopping(repository, settings, session_id)
    assert created["kind"] == "run_created"
    assert created["run"]["status"] == "queued"
    assert repository.consents(session_id) == []


def test_api_consent_reply_also_runs_jd_browser_fallback(
    settings, repository, shopping_request, monkeypatch
):
    from worthpilot.api import create_app

    driver = FakeDriver({jd_search_url("笔记本电脑"): search_html()})
    clock = FakeClock()
    monkeypatch.setattr(
        jd_fallback,
        "_build_adapter",
        lambda s: make_adapter(s.jd_browser_config(), driver, clock),
    )
    request = jd_request_from(shopping_request).model_dump(mode="json")
    app = create_app(jd_live_settings(settings), repository)
    with TestClient(app) as client:
        session = client.post("/api/v1/sessions").json()
        created = client.post(
            f"/api/v1/sessions/{session['id']}/consents",
            json={"type": "jd_browser_access", "scope": {"request": request}},
        )
        assert created.status_code == 201
        reply = client.post(
            f"/api/v1/sessions/{session['id']}/consent-reply",
            json={"message": "可以"},
        )
        assert reply.status_code == 200
        payload = reply.json()
        assert payload["decision"] == "allow"
        assert payload["jd_browser"]["status"] == "collected"
        assert "https://item.jd.com/100012345678.html" in payload["reply"]
        assert payload["consent"]["executed_at"] is not None
    assert driver.fetched == [jd_search_url("笔记本电脑")]
