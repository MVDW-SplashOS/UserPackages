#!/usr/bin/env python3
"""Moves the state and the files of a sync between here and the server (SFTP only).

  upload.py state DIR              fetches the state of the last sync
  upload.py push OUT STATE DELETE  uploads, the list last; then deletes
"""
import io, os, queue, stat, sys, tarfile, threading
from pathlib import Path

import paramiko

HOST, PORT = os.environ.get("USRPKG_HOST", "iloot.it"), int(os.environ.get("USRPKG_PORT", 221))
ROOT = os.environ.get("USRPKG_ROOT", "/splashos_usrpkg")
HERE = Path(__file__).resolve().parent
STATE = "store/state.tar.gz"


def connect():
    ssh = paramiko.SSHClient()
    # the server's key is in this repository: nobody can stand in for it
    ssh.load_host_keys(os.environ.get("USRPKG_KNOWN_HOSTS", HERE / "known_hosts"))
    ssh.connect(HOST, port=PORT, username=os.environ["SFTP_USER"], key_filename=os.environ["SFTP_KEY_FILE"], look_for_keys=False, allow_agent=False, timeout=30)
    sftp = ssh.open_sftp()
    sftp.ssh = ssh
    return sftp


def put(sftp, data, name):
    """Never half a file under its real name."""
    to = f"{ROOT}/{name}"
    new = f"{to}.new"
    if isinstance(data, Path):
        sftp.put(str(data), new)
    else:
        sftp.putfo(io.BytesIO(data), new)
    sftp.chmod(new, 0o644)
    sftp.posix_rename(new, to)


def folders(sftp, names):
    want = set()
    for n in names:
        p = Path(n).parent
        while str(p) != ".":
            want.add(str(p))
            p = p.parent
    have = {}
    for d in sorted(want):
        try:
            have[d] = {e.filename: e.st_size for e in sftp.listdir_attr(f"{ROOT}/{d}") if not stat.S_ISDIR(e.st_mode)}
        except FileNotFoundError:
            sftp.mkdir(f"{ROOT}/{d}", 0o755)
            have[d] = {}
    return have


def each(items, work, n=6):
    """The same work over a few connections side by side."""
    q, wrong = queue.Queue(), []
    for i in items:
        q.put(i)

    def go():
        try:
            sftp = connect()
            while not wrong:
                work(sftp, q.get_nowait())
        except queue.Empty:
            sftp.ssh.close()
        except Exception as e:
            wrong.append(e)

    ts = [threading.Thread(target=go) for _ in range(min(n, len(items)))]
    [t.start() for t in ts]
    [t.join() for t in ts]
    if wrong:
        raise wrong[0]


def push(out, state, delete):
    files = {str(f.relative_to(out)): f for f in out.rglob("*") if f.is_file()}
    sftp = connect()
    have = folders(sftp, [*files, STATE])
    # objects and lists are named after what is in them: there already means the same
    fixed = ("objects/", "deltas/", "delta-indexes/", "summaries/")
    first = [n for n in files if n.startswith(fixed) and have[str(Path(n).parent)].get(Path(n).name) != files[n].stat().st_size]
    each(first, lambda s, n: put(s, files[n], n))
    last = ["summary.idx.sig", "summary.idx"]
    for n in [n for n in files if not n.startswith(fixed) and n not in last] + [n for n in last if n in files]:
        put(sftp, files[n], n)
    pack = io.BytesIO()
    with tarfile.open(fileobj=pack, mode="w:gz") as t:
        t.add(state, ".")
    put(sftp, pack.getvalue(), STATE)
    print(f"uploaded {len(first)} new files")
    old = [n for n in delete.read_text().split("\n") if n.startswith(fixed) and ".." not in n]

    def remove(s, n):
        try:
            s.remove(f"{ROOT}/{n}")
        except FileNotFoundError:
            pass
    each(old, remove)
    print(f"deleted {len(old)} old files")
    sftp.ssh.close()


def fetch_state(to):
    sftp = connect()
    to.mkdir(parents=True, exist_ok=True)
    try:
        with sftp.open(f"{ROOT}/{STATE}") as f:
            data = f.read()
    except FileNotFoundError:
        print("no state yet: this is the first sync")
        return
    finally:
        sftp.ssh.close()
    with tarfile.open(fileobj=io.BytesIO(data)) as t:
        t.extractall(to, filter="data")
    print("state:", ", ".join(sorted(d.name for d in to.iterdir())))


if __name__ == "__main__":
    if sys.argv[1] == "state":
        fetch_state(Path(sys.argv[2]))
    else:
        push(Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4]))
