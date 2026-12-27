"""
Playwright headless Chromium verification across all 10 Tomato Live frontend pages,
responsive viewports (375px, 768px, 1440px), and the 5-step interactive demo flow.
"""

import argparse
import sys
import uuid

from playwright.sync_api import sync_playwright

ALL_PAGES = [
    "index.html",
    "login.html",
    "register.html",
    "customer.html",
    "restaurant.html",
    "rider.html",
    "admin.html",
    "tracking.html",
    "support.html",
    "demo.html",
]

VIEWPORTS = [
    ("desktop", 1440, 900),
    ("tablet", 768, 1024),
    ("mobile", 375, 812),
]


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify Tomato Live frontend with Playwright")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    args = parser.parse_args()
    base = args.base_url.rstrip("/")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        page = context.new_page()

        page_errors: list[str] = []
        server_errors: list[str] = []
        console_errors: list[str] = []

        page.on("pageerror", lambda err: page_errors.append(f"{page.url}: {err}"))
        page.on(
            "response",
            lambda res: (
                server_errors.append(f"{res.status} {res.url}") if res.status >= 500 else None
            ),
        )
        page.on(
            "console",
            lambda msg: (
                console_errors.append(f"{page.url}: {msg.text}")
                if msg.type == "error"
                and "401" not in msg.text
                and "403" not in msg.text
                and "Failed to load resource" not in msg.text
                else None
            ),
        )

        # 1. Verify all 10 pages load & responsive viewports have no horizontal overflow
        for vp_name, width, height in VIEWPORTS:
            page.set_viewport_size({"width": width, "height": height})
            pages_to_check = (
                ALL_PAGES
                if vp_name == "desktop"
                else [
                    "index.html",
                    "demo.html",
                    "customer.html",
                    "tracking.html",
                ]
            )
            for path in pages_to_check:
                resp = page.goto(f"{base}/{path}", wait_until="domcontentloaded")
                assert resp is not None and resp.status == 200, f"Failed {path}: {resp}"
                page.wait_for_timeout(400)
                overflow = page.evaluate(
                    "document.documentElement.scrollWidth > window.innerWidth + 2"
                )
                assert (
                    not overflow
                ), f"Horizontal overflow on {path} at {vp_name} ({width}x{height})"

        # 2. Verify index.html live health badge
        page.set_viewport_size({"width": 1440, "height": 900})
        page.goto(f"{base}/index.html", wait_until="networkidle")
        badge_text = page.locator("#live-health-badge").inner_text()
        assert "Checking" not in badge_text, f"Health badge did not update: {badge_text}"
        print(f"INDEX_HEALTH_BADGE={badge_text}")

        # 3. Verify registration flow -> customer dashboard
        page.goto(f"{base}/register.html", wait_until="domcontentloaded")
        tag = uuid.uuid4().hex[:8]
        page.fill("#full_name", "Playwright Customer")
        page.fill("#email", f"pw_{tag}@example.com")
        page.fill("#password", "Password123!")
        page.select_option("#role", "customer")
        page.click("button[type='submit']")
        page.wait_for_url("**/customer.html", timeout=10000)
        print("REGISTER_AND_REDIRECT_OK=customer.html")

        # 4. Verify 5-step interactive demo flow on demo.html
        page.goto(f"{base}/demo.html", wait_until="networkidle")
        demo_health = page.locator("#demo-health").inner_text()
        assert "Checking" not in demo_health, f"Demo health badge stuck: {demo_health}"

        page.click("#step-actors")
        page.wait_for_function(
            "document.getElementById('demo-log').innerText.includes('Actors provisioned')",
            timeout=10000,
        )
        page.click("#step-order")
        page.wait_for_function(
            "document.getElementById('demo-log').innerText.includes('Order created:')",
            timeout=10000,
        )
        page.click("#step-pay")
        page.wait_for_function(
            "document.getElementById('demo-log').innerText.includes('order status: READY')",
            timeout=10000,
        )
        offer_accepted = False
        for _ in range(8):
            page.click("#step-offer")
            page.wait_for_timeout(800)
            if page.evaluate(
                "document.getElementById('demo-log').innerText.includes('accepted (')"
            ):
                offer_accepted = True
                break
        assert offer_accepted, "Demo Step 4 offer was not accepted in time"
        page.click("#step-complete")
        page.wait_for_function(
            "document.getElementById('demo-log').innerText.includes('AI support verified')",
            timeout=25000,
        )
        demo_log = page.locator("#demo-log").inner_text()
        assert (
            "groq_tool_calling" in demo_log or "deterministic_fallback" in demo_log
        ), f"Expected AI mode in demo log: {demo_log}"
        print("DEMO_5_STEP_WORKFLOW_OK=True")

        browser.close()

    assert not page_errors, f"Uncaught page errors: {page_errors}"
    assert not server_errors, f"5xx server responses: {server_errors}"
    assert not console_errors, f"Browser console errors: {console_errors}"
    print("PLAYWRIGHT_VERIFICATION_PASSED pages=10 viewports=3")
    return 0


if __name__ == "__main__":
    sys.exit(main())
