"""One secret in the Mac's Keychain. Nook's own database isn't encrypted, so a key to somebody's account doesn't belong there."""
import json
import os
import subprocess

from . import config

TOOL = "/usr/bin/security"
MISSING = 44               # what the tool ends with if there is no such item


class KeychainError(Exception):
    pass


def _run(*args, typed=None):
    try:
        return subprocess.run([TOOL, *args], input=typed, capture_output=True, text=True, timeout=60)
    except FileNotFoundError:
        raise KeychainError("Nook keeps this key in the Mac's Keychain, and there is none here.")
    except subprocess.TimeoutExpired:
        raise KeychainError("The Mac's Keychain didn't answer. If a window asks for your password, answer it and try again.")


def _item(name):
    return "-a", config.PREFIX, "-s", f"Nook {name}"     # a second Nook with other data has its own


def _file(change=None):
    """For tests: a file in place of the Keychain."""
    try:
        with open(config.KEYCHAIN) as f:
            items = json.load(f)
    except FileNotFoundError:
        items = {}
    if change:
        change(items)
        with open(os.open(config.KEYCHAIN, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
            json.dump(items, f)
    return items


def save(name, secret):
    """The secret may only hold letters, digits, - and _."""
    if not secret.replace("-", "").replace("_", "").isalnum() or not secret.isascii():
        raise KeychainError("That can't be a key.")
    if config.KEYCHAIN:
        _file(lambda items: items.update({name: secret}))
    else:
        _, account, _, service = _item(name)
        # typed, not given as an argument: every program on this Mac can see those
        _run("-i", typed=f'add-generic-password -U -a "{account}" -s "{service}" -w "{secret}"\n')
    if read(name) != secret:       # typed commands don't reliably say whether they worked
        raise KeychainError("The Mac's Keychain didn't keep the key. Unlock it in the Keychain Access app and try again.")


def read(name):
    """The secret, or None if there is none."""
    if config.KEYCHAIN:
        return _file().get(name)
    p = _run("find-generic-password", *_item(name), "-w")
    if p.returncode == MISSING:
        return None
    if p.returncode:
        raise KeychainError("Nook couldn't read its key from the Mac's Keychain. Unlock it in the Keychain Access app and try again.")
    return p.stdout.rstrip("\n")


def has(name):
    """Whether it is there, without reading it."""
    if config.KEYCHAIN:
        return name in _file()
    return _run("find-generic-password", *_item(name)).returncode != MISSING


def delete(name):
    if config.KEYCHAIN:
        _file(lambda items: items.pop(name, None))
    elif _run("delete-generic-password", *_item(name)).returncode not in (0, MISSING):
        raise KeychainError("Nook couldn't remove its key from the Mac's Keychain. Unlock it in the Keychain Access app and try again.")
