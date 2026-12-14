"""Run with Python 3.14+ and leave open. Ctrl-C stops the Gmail IDLE listener.
Configuration lives in the ignored .env.project-mail JSON file at the repo root.
Use --config with a separate JSON file for each additional project.
"""
import argparse
import getpass
import os
import plistlib
import shutil
import imaplib
import json
import re
import ssl
import subprocess
import sys
import time
from email import policy
from email.parser import BytesParser
from pathlib import Path


def matches(raw, config):
    message = BytesParser(policy=policy.default).parsebytes(raw)
    addresses = getattr(message.get("From"), "addresses", ())
    if len(addresses) != 1 or addresses[0].addr_spec.lower() not in config["senders"]:
        return False
    phrase = r"\s+".join(map(re.escape, config["phrase"].split()))
    pattern = re.compile(r"\b" + phrase + r"\b", re.I)
    if pattern.search(str(message.get("Subject", ""))):
        return True
    body = message.get_body(preferencelist=("plain", "html"))
    if body is None:
        return False
    text = body.get_content()
    if body.get_content_subtype() == "html":
        from html import unescape
        text = unescape(re.sub(r"<[^>]*>", " ", re.split(r"(?i)<blockquote\b", text)[0]))
    text = re.split(r"(?im)^\s*(?:>|On .+ wrote:|--+ Original Message --+)", text)[0]
    return bool(pattern.search(text))


def checked(result):
    status, data = result
    if status != "OK":
        raise imaplib.IMAP4.abort("Gmail rejected the mailbox operation")
    return data


def scan(mail, config, cursor):
    checked(mail.select("INBOX"))
    validity = mail.response("UIDVALIDITY")[1][0].decode()
    end = int(mail.response("UIDNEXT")[1][0])
    if cursor.get("validity") != validity:
        cursor.update(validity=validity, start=end)
    start = cursor["start"]
    if start >= end:
        return
    # Ask Gmail for sender candidates before downloading any message bodies.
    ids = set()
    for address in config["senders"]:
        data = checked(mail.uid("SEARCH", None, "UID", f"{start}:{end-1}", "FROM", address))
        ids.update(data[0].split())
    for uid in sorted(ids, key=int):
        data = checked(mail.uid("FETCH", uid, "(BODY.PEEK[])"))
        raw = next((item[1] for item in data if isinstance(item, tuple)), None)
        if raw and matches(raw, config):
            checked(mail.uid("STORE", uid, "+FLAGS.SILENT", r"(\Flagged)"))
            print("Starred in Gmail:", config["phrase"], uid.decode(), flush=True)
            if sys.platform == "darwin":
                subprocess.run(["osascript", "-e", "on run argv", "-e",
                                'display notification (item 1 of argv) with title "Gmail match"',
                                "-e", "end run", "--", config["phrase"]], check=False)
        cursor["start"] = int(uid) + 1
    cursor["start"] = end


def listen(mail, config, state):
    cursor = json.loads(state.read_text()) if state.exists() else {}
    while True:
        previous = cursor.copy()
        scan(mail, config, cursor)
        if cursor != previous:
            temp = state.with_suffix(".tmp")
            temp.write_text(json.dumps(cursor))
            temp.replace(state)
        # Renew the IMAP IDLE connection before the server timeout.
        with mail.idle(duration=25 * 60) as events:
            for event, _ in events:
                if event == "BYE":
                    raise imaplib.IMAP4.abort("Server disconnected")
                if event == "EXISTS":
                    break


def watch(config, password, state):
    while True:
        try:
            with imaplib.IMAP4_SSL("imap.gmail.com", ssl_context=ssl.create_default_context(),
                                  timeout=30) as mail:
                mail.login(config["account"], password)
                print("Watching Gmail Inbox for", config["phrase"], flush=True)
                listen(mail, config, state)
        except (OSError, imaplib.IMAP4.abort) as error:
            print("Connection interrupted, retrying in 30 seconds.", error, file=sys.stderr)
            time.sleep(30)
        except imaplib.IMAP4.error as error:
            raise SystemExit(f"Gmail error: {error}") from error


SERVICE = "app.techopolis.project-mail.meetings"
HOME = Path.home() / "Library" / "Application Support" / SERVICE


def keychain(account):
    fields = ["-a", account, "-s", SERVICE]
    return subprocess.check_output(
        ["/usr/bin/security", "find-generic-password", *fields, "-w"], text=True
    ).strip().replace(" ", "")


def prompt_password(account):
    print(f"Open https://myaccount.google.com/apppasswords for {account}.")
    print("Create an app password named Perspective Meetings. Do not enter your Google sign-in password.")
    while True:
        password = "".join(getpass.getpass("Paste the 16-character app password once: ").split())
        if re.fullmatch(r"[a-zA-Z0-9]{16}", password):
            return password
        print("Expected 16 letters or digits. Spaces are optional. Ctrl-C cancels.")


def verify_and_save(account):
    if not re.fullmatch(r"[a-zA-Z0-9._+%-]+@[a-zA-Z0-9.-]+", account):
        raise SystemExit("Check the Gmail account in the configuration.")
    password = prompt_password(account)
    try:
        with imaplib.IMAP4_SSL("imap.gmail.com", ssl_context=ssl.create_default_context(),
                              timeout=30) as mail:
            mail.login(account, password)
            checked(mail.select("INBOX", readonly=True))
            if b"IDLE" not in b" ".join(checked(mail.capability())).upper().split():
                raise SystemExit("This server does not advertise IDLE.")
    except (imaplib.IMAP4.error, OSError) as error:
        raise SystemExit(f"Gmail verification failed for {account}. Nothing saved. {error}") from None

    # Pass only validated fields through stdin. Keep the secret out of process arguments.
    command = f"add-generic-password -a {account} -s {SERVICE} -U -w {password}\n"
    result = subprocess.run(["/usr/bin/security", "-i"], input=command, text=True,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if result.returncode or keychain(account) != password:
        raise SystemExit("Gmail verified but Keychain storage failed. Setup stopped.")


def install(config, source):
    verify_and_save(config["account"])
    HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    script = HOME / "project_mail.py"
    settings = HOME / "config.json"
    shutil.copyfile(__file__, script)
    shutil.copyfile(source, settings)
    agent = Path.home() / "Library" / "LaunchAgents" / (SERVICE + ".plist")
    agent.parent.mkdir(parents=True, exist_ok=True)
    domain = f"gui/{os.getuid()}"
    target = domain + "/" + SERVICE
    if subprocess.run(["launchctl", "print", target], stdout=subprocess.DEVNULL,
                      stderr=subprocess.DEVNULL).returncode == 0:
        subprocess.run(["launchctl", "bootout", target], check=True)
    agent.write_bytes(plistlib.dumps({
        "Label": SERVICE,
        "ProgramArguments": [sys.executable, "-I", str(script), "--background",
                             "--config", str(settings)],
        "RunAtLoad": True,
        "KeepAlive": {"Crashed": True},
        "StandardErrorPath": str(HOME / "errors.log"),
        "StandardOutPath": str(HOME / "watch.log"),
    }))
    subprocess.run(["launchctl", "bootstrap", domain, str(agent)], check=True)
    subprocess.run(["launchctl", "print", target], check=True, stdout=subprocess.DEVNULL)
    print("Gmail verified. Login agent registered. Logs in", HOME)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path,
                        default=Path(__file__).resolve().parents[1] / ".env.project-mail")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--install", action="store_true",
                      help="Verify Gmail and start a macOS login agent with Keychain")
    mode.add_argument("--background", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not hasattr(imaplib.IMAP4, "idle"):
        parser.error("Use Python 3.14 or newer.")
    config = json.loads(args.config.read_text())
    if not config["phrase"].strip() or not config["senders"]:
        parser.error("Supply a phrase and at least one sender.")
    config["senders"] = [address.strip().lower() for address in config["senders"]]
    if args.background:
        watch(config, keychain(config["account"]), HOME / "cursor.json")
        sys.exit()
    if not sys.stdin.isatty():
        parser.error("Start in an interactive terminal for the private password prompt.")
    try:
        if args.install:
            install(config, args.config)
            sys.exit()
        password = prompt_password(config["account"])
        watch(config, password, args.config.with_name(args.config.name + ".cursor"))
    except KeyboardInterrupt:
        print("Stopped.")
