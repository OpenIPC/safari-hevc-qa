#!/usr/bin/env python3
"""Talk on a plain-HTTP camera page through the talk window, in real Safari
(OpenIPC/majestic-webui#762).

tools/talk-stub.py stands in for the camera and the share host. This driver:

  1. opens the camera's page over plain HTTP and checks Safari calls it
     insecure, and the WebUI's talk relay is offered there;
  2. clicks Talk, a real click, which is what lets the page open a popup;
  3. in the popup: checks it is a secure context with a microphone API,
     clicks "Start talking", and waits for "Talking";
  4. checks the camera stand-in received audio frames, and the camera page
     says Talking too;
  5. turns Talk off on the camera page: the popup must close and the camera
     page's socket with it;
  6. turns Talk on again: the popup must start by itself (the camera is
     remembered), then the person closes the popup, and the camera page must
     notice and close its socket.

Usage: run-talk.py <opener-url> [seconds-to-talk]
Prints one JSON line per step and PASS/FAIL. Screenshots go to shots/.
Exit 1 on a failed check, 0 on pass, 2 on a harness failure.
"""
import json
import os
import sys
import time
import urllib.request

URL = sys.argv[1]
TALK_S = int(sys.argv[2]) if len(sys.argv) > 2 else 6
STATE_URL = URL.rsplit("/", 1)[0] + "/stub/state"
SHOTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "shots")

try:
    from selenium import webdriver
    from selenium.webdriver.common.by import By
    from selenium.webdriver.safari.options import Options
except Exception as e:  # noqa
    print("HARNESS: selenium unavailable: %s" % e)
    sys.exit(2)

POPUP = """return (function () {
  const $ = (id) => document.getElementById(id);
  return { url: location.href, secure: window.isSecureContext, md: !!navigator.mediaDevices,
    gum: !!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia),
    opener: !!window.opener, status: $('status') ? $('status').textContent : null,
    camera: $('camera') ? $('camera').textContent : null, origin: $('origin') ? $('origin').textContent : null,
    start: $('start') ? !$('start').hidden : null, stop: $('stop') ? !$('stop').hidden : null };
})()"""


def stub():
    with urllib.request.urlopen(STATE_URL, timeout=5) as r:
        return json.loads(r.read())


def say(step, **kw):
    print(json.dumps(dict(step=step, **kw)), flush=True)


def shot(driver, name):
    try:
        os.makedirs(SHOTS, exist_ok=True)
        driver.save_screenshot(os.path.join(SHOTS, name + ".png"))
    except Exception:  # noqa
        pass


def wait(fn, secs, every=0.5):
    end = time.time() + secs
    v = fn()
    while not v and time.time() < end:
        time.sleep(every)
        v = fn()
    return v


def main():
    fails = []
    try:
        driver = webdriver.Safari(options=Options())
    except Exception as e:  # noqa
        print("HARNESS: could not start Safari WebDriver: %s" % e)
        return 2
    try:
        driver.set_page_load_timeout(30)
        driver.get(URL)
        page = driver.current_window_handle
        p0 = driver.execute_script("return window.__talk()")
        say("camera page", **p0, ua=driver.execute_script("return navigator.userAgent"))
        if p0["secure"]:
            fails.append("the camera page is a secure context, so this tests nothing")
        if not p0["available"]:
            fails.append("the talk relay is not offered on the plain-HTTP page")

        # 2. A real click on Talk. Frames are counted from here, not from
        # whatever the stand-in received before this run.
        frames0 = stub()["frames"]
        driver.find_element(By.ID, "talk").click()
        popup = wait(lambda: next((h for h in driver.window_handles if h != page), None), 10)
        if not popup:
            say("popup", opened=False, page=driver.execute_script("return window.__talk()"))
            fails.append("no talk window opened (blocked?)")
            raise StopIteration
        driver.switch_to.window(popup)
        wait(lambda: driver.execute_script(POPUP).get("start") or "Asking" in (driver.execute_script(POPUP).get("status") or ""), 15)
        w = driver.execute_script(POPUP)
        say("talk window", **w)
        shot(driver, "1-window")
        if not w["secure"]:
            fails.append("the talk window is not a secure context")
        if not w["gum"]:
            fails.append("the talk window has no getUserMedia")
        if not w["opener"]:
            fails.append("the talk window lost its opener")

        # 3. Start talking, as the person does the first time.
        if w.get("start"):
            driver.find_element(By.ID, "start").click()
        talking = wait(lambda: (driver.execute_script(POPUP).get("status") or "") == "Talking", 25)
        w = driver.execute_script(POPUP)
        say("after start", **w)
        shot(driver, "2-after-start")
        if not talking:
            fails.append("the talk window never said Talking: %r" % w.get("status"))
            driver.switch_to.window(page)
            say("camera page", **driver.execute_script("return window.__talk()"), stub=stub())
            raise StopIteration

        # 4. Audio reaches the camera; the camera page agrees.
        time.sleep(TALK_S)
        s1 = stub()
        driver.switch_to.window(page)
        p1 = driver.execute_script("return window.__talk()")
        say("talking", page=p1, stub=s1)
        if s1["frames"] - frames0 < 10 * TALK_S:
            fails.append("the camera received %d audio frames in %d s" % (s1["frames"] - frames0, TALK_S))
        if p1["label"] != "Talking":
            fails.append("the camera page says %r while the window talks" % p1["label"])

        # 5. Talk off on the camera page closes the window and the socket.
        driver.find_element(By.ID, "talk").click()
        gone = wait(lambda: popup not in driver.window_handles, 5)
        s2 = wait(lambda: (lambda s: s if s["open"] == 0 else None)(stub()), 5) or stub()
        say("talk off", window_closed=bool(gone), page=driver.execute_script("return window.__talk()"), stub=s2)
        if not gone:
            fails.append("Talk off left the talk window open")
        if s2["open"]:
            fails.append("Talk off left %d socket(s) open" % s2["open"])

        # 6. Again: remembered, so it starts by itself; then the person closes it.
        frames_before = stub()["frames"]
        driver.find_element(By.ID, "talk").click()
        popup = wait(lambda: next((h for h in driver.window_handles if h != page), None), 10)
        if not popup:
            fails.append("the second talk window did not open")
            raise StopIteration
        driver.switch_to.window(popup)
        auto = wait(lambda: (driver.execute_script(POPUP).get("status") or "") == "Talking", 25)
        w = driver.execute_script(POPUP)
        say("second window", auto_started=bool(auto), **w)
        if not auto:
            fails.append("the remembered camera did not start by itself: %r" % w.get("status"))
        time.sleep(3)
        second = stub()["frames"] - frames_before
        if second < 10 * 3:
            fails.append("the second session's camera received %d audio frames in 3 s" % second)
        driver.close()  # the person closes the window
        driver.switch_to.window(page)
        off = wait(lambda: not driver.execute_script("return window.__talk()")["active"], 5)
        s3 = wait(lambda: (lambda s: s if s["open"] == 0 else None)(stub()), 5) or stub()
        say("window closed by the person", page=driver.execute_script("return window.__talk()"), stub=s3,
            frames_in_second=s3["frames"] - frames_before)
        if not off:
            fails.append("the camera page did not notice its window closed")
        if s3["open"]:
            fails.append("a closed window left %d socket(s) open" % s3["open"])
    except StopIteration:
        pass
    except Exception as e:  # noqa
        print("HARNESS: %s" % e)
        try:
            shot(driver, "harness-error")
        except Exception:  # noqa
            pass
        driver.quit()
        return 2
    driver.quit()
    if fails:
        for f in fails:
            print("FAIL: " + f)
        return 1
    print("PASS: Safari talks to a plain-HTTP camera through the talk window")
    return 0


if __name__ == "__main__":
    sys.exit(main())
