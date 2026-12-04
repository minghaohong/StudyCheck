"""真实子进程故障注入，验证从 pending 激活到恢复入口的完整调用链。"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path
import pytest
from update import version_manager as vm
from update.startup_supervisor import supervise, acquire_start_lock


def version(base,name):
    exe=base/"versions"/name/"system"/"StudyCheck.exe"
    exe.parent.mkdir(parents=True,exist_ok=True)
    exe.write_bytes(("program "+name).encode())
    return exe


def pair(tmp_path):
    base=tmp_path/"app"
    vm.ensure_layout(base)
    old=version(base,"0.12.1")
    new=version(base,"0.13.0")
    vm.activate(base,"0.12.1")
    data=base/"user_data"/"data"/"answers.json"
    data.parent.mkdir(parents=True)
    data.write_text('{"answer":"keep"}')
    vm.write_pending(base,"0.13.0",ok=True)
    plan=vm.startup_plan(base,old,running_version="0.12.1")
    assert plan["action"]=="handoff"
    return base,old,new,data


def child_launcher(tmp_path,mode):
    script=tmp_path/"child.py"
    script.write_text("""
import os,sys,time
from pathlib import Path
from update import version_manager as vm
base=Path(os.environ[vm.BASE_ENV])
if os.environ.get(vm.START_TOKEN_ENV) and vm.read_current(base)["version"]=="0.13.0":
    mode=sys.argv[1]
    if mode=='crash': sys.exit(7)
    if mode=='ready': vm.mark_start_ready(base)
    time.sleep(20)
else:
    (base/'recovered.txt').write_text(vm.read_current(base)['version'])
    vm.mark_start_ready(base)
    time.sleep(20)
""",encoding="utf-8")
    children=[]
    def launch(args,**kwargs):
        kwargs["env"]["PYTHONPATH"]=str(Path(vm.__file__).resolve().parents[1])+os.pathsep+kwargs["env"].get("PYTHONPATH", "")
        process=subprocess.Popen([sys.executable,str(script),mode],**kwargs)
        children.append(process)
        return process
    return launch,children


def cleanup(children):
    for child in children:
        if child.poll() is None:
            child.terminate()
        child.wait(timeout=5)


@pytest.mark.parametrize("mode",["crash","hang"])
def test_failed_candidate_automatically_launches_old_version(tmp_path,mode):
    base,old,new,data=pair(tmp_path)
    launcher,children=child_launcher(tmp_path,mode)
    try:
        result=supervise(base,new,popen=launcher,timeout=2,settle_seconds=0.2)
        assert result["action"]=="rollback"
        assert vm.read_current(base)["version"]=="0.12.1"
        until=time.monotonic()+5
        while not (base/"recovered.txt").exists() and time.monotonic()<until:
            time.sleep(0.05)
        assert (base/"recovered.txt").read_text()=="0.12.1"
        assert data.read_text()=='{"answer":"keep"}'
        assert "0.13.0" in vm.read_json(base/vm.FAILED_FILE)
        assert not vm.read_pending(base)
        with pytest.raises(vm.VersionManagerError): vm.activate(base,"0.13.0")
    finally: cleanup(children)


def test_healthy_candidate_keeps_new_version_and_answers(tmp_path):
    base,old,new,data=pair(tmp_path)
    launcher,children=child_launcher(tmp_path,"ready")
    try:
        result=supervise(base,new,popen=launcher,timeout=3,settle_seconds=0.2)
        assert result["action"]=="ready"
        assert vm.read_current(base)["version"]=="0.13.0"
        assert not (base/"recovered.txt").exists()
        assert data.read_text()=='{"answer":"keep"}'
    finally: cleanup(children)


def test_installer_tree_is_snapshotted_and_restorable(tmp_path):
    base=tmp_path/"app"
    vm.ensure_layout(base)
    old=base/"system"/"StudyCheck.exe"
    old.parent.mkdir()
    old.write_bytes(b"old-exe")
    (old.parent/"library.dll").write_bytes(b"old-library")
    new=version(base,"0.13.0")
    vm.activate_installed(base,"0.12.1",exe_path=str(old))
    vm.write_pending(base,"0.13.0",ok=True)
    vm.startup_plan(base,old,running_version="0.12.1")
    old.write_bytes(b"installer-later-replaced-it")
    restored=vm.rollback(base)
    assert Path(restored["exe"]).read_bytes()==b"old-exe"
    assert Path(restored["exe"]).parent.joinpath("library.dll").read_bytes()==b"old-library"


def test_corrupt_snapshot_does_not_destroy_candidate_pointer(tmp_path):
    base,old,new,_=pair(tmp_path)
    old.write_bytes(b"corrupt")
    with pytest.raises(vm.VersionManagerError): vm.rollback(base)
    assert vm.read_current(base)["version"]=="0.13.0"
    assert new.is_file()


def test_missing_previous_exe_keeps_current_and_does_not_quarantine(tmp_path):
    base,old,new,_=pair(tmp_path)
    old.unlink()
    with pytest.raises(vm.VersionManagerError): vm.rollback(base)
    assert new.is_file()
    assert vm.read_current(base)["version"]=="0.13.0"


def test_corrupt_pointer_recovers_last_known_version(tmp_path):
    base,old,new,_=pair(tmp_path)
    (base/vm.CURRENT_FILE).write_text("broken-json")
    plan=vm.startup_plan(base,new,running_version="0.13.0")
    assert vm.read_current(base)["version"]=="0.12.1"
    assert Path(plan["target"])==old


def test_start_lock_and_stale_ready_marker(tmp_path,monkeypatch):
    base,old,new,_=pair(tmp_path)
    lock=acquire_start_lock(base)
    assert lock is not None
    try: assert acquire_start_lock(base) is None
    finally: lock.close()
    monkeypatch.setenv(vm.START_TOKEN_ENV,"correct")
    vm.mark_start_begin(base)
    monkeypatch.setenv(vm.START_TOKEN_ENV,"stale")
    assert vm.mark_start_ready(base)["action"]=="noop"
    assert vm.read_json(base/vm.START_MARKER_FILE)["token"]=="correct"



def test_spawn_error_restores_old_pointer_once(tmp_path):
    base,old,new,_=pair(tmp_path)
    launcher,children=child_launcher(tmp_path,"ready")
    def fail_candidate(args,**kwargs):
        if Path(args[0])==new: raise OSError("simulated executable loading error")
        return launcher(args,**kwargs)
    try:
        result=supervise(base,new,popen=fail_candidate,timeout=1,settle_seconds=0.2)
        assert result["action"]=="rollback"
        assert vm.read_current(base)["version"]=="0.12.1"
        assert len(children)==1
    finally:cleanup(children)


def test_legacy_installer_handoff_starts_supervisor(tmp_path,monkeypatch):
    import client_launcher
    from update import startup_supervisor
    base,old,new,_=pair(tmp_path)
    monkeypatch.setattr(client_launcher,"_hot_update_base",lambda:base)
    monkeypatch.setattr(sys,"executable",str(new))
    monkeypatch.setattr(sys,"argv",[str(new)])
    monkeypatch.setenv(vm.HANDOFF_ENV,"1")
    monkeypatch.delenv(vm.START_TOKEN_ENV,raising=False)
    calls=[]
    monkeypatch.setattr(startup_supervisor,"supervise",lambda *args,**kwargs:calls.append(args) or {"action":"ready"})
    client_launcher.main()
    assert len(calls)==1 and Path(calls[0][1])==new


def test_failed_version_cannot_take_over_after_rollback(tmp_path):
    base,old,new,_=pair(tmp_path)
    vm.rollback(base)
    installed=base/"system"/"StudyCheck.exe"
    installed.parent.mkdir();installed.write_bytes(b"failed fresh install")
    plan=vm.startup_plan(base,installed,running_version="0.13.0")
    assert plan["reason"]!="fresh_install_takes_over"
    assert vm.read_current(base)["version"]=="0.12.1"
