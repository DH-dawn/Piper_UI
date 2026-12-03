#!/usr/bin/env python3
"""Build a relocatable Linux app and an Ubuntu amd64 .deb without installing it."""
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
from datetime import datetime, timezone
from importlib.metadata import distribution
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / 'dist'
WORK = ROOT / 'build-packaging'
VERSION = '1.0.6+20261203'
SOURCE_FILES = (
    '.gitignore', 'README.MD', 'README(EN).md', 'piper_ui.py', 'can_activate.sh', 'find_all_can_port.sh',
    'scripts/__init__.py', 'scripts/WidgetCreator.py', 'scripts/app_resources.py',
    'scripts/bundle_checks.py', 'scripts/forward_dialog.py', 'scripts/forwarding.py',
    'scripts/joint_control_window.py', 'scripts/log_view.py', 'scripts/port_lease.py',
    'scripts/runtime_status.py', 'tests/test_forwarding.py', 'tests/test_runtime.py',
    'packaging/PiperControl.spec', 'packaging/build_release.py', 'packaging/install-desktop.sh',
    'packaging/piper-control.desktop', 'packaging/requirements-build.txt', 'packaging/start.sh',
    'packaging/使用说明.txt',
)
PACKAGES = ('piper_sdk', 'python-can', 'PyQt5', 'PyQt5-Qt5', 'PyQt5-sip',
            'wrapt', 'typing_extensions', 'packaging', 'pyinstaller', 'pyinstaller-hooks-contrib')
DEPENDENCIES = ('libc6 (>= 2.35), libstdc++6, libgcc-s1, zlib1g, libglib2.0-0, '
                'libgl1, libegl1, libdbus-1-3, libx11-6, libx11-xcb1, libxext6, '
                'libxrender1, libsm6, libice6, libxcb1, libxcb-xinerama0, libxcb-cursor0, '
                'libxcb-icccm4, libxcb-image0, libxcb-keysyms1, libxcb-render-util0, '
                'libxcb-randr0, libxcb-render0, libxcb-shape0, libxcb-shm0, '
                'libxcb-sync1, libxcb-xfixes0, libxcb-xkb1, libxkbcommon-x11-0, '
                'libfontconfig1, libfreetype6, sudo, iproute2, ethtool, can-utils, fonts-noto-cjk')


def run(*args):
    subprocess.run([str(arg) for arg in args], check=True, cwd=ROOT)


def copy_release_source(destination: Path):
    """Include the files needed to run, verify and rebuild the release."""
    for name in SOURCE_FILES:
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / name, target)


def main():
    if sys.platform != 'linux' or platform.machine() != 'x86_64':
        raise SystemExit('This recipe targets Linux x86_64 / Ubuntu 22.04.')
    DIST.mkdir(exist_ok=True)
    WORK.mkdir(exist_ok=True)
    run(sys.executable, '-m', 'PyInstaller', '--noconfirm', '--clean',
        '--workpath', WORK / 'pyinstaller', '--distpath', DIST, ROOT / 'packaging/PiperControl.spec')
    bundle = DIST / 'PiperControl'
    for name in ('start.sh', 'install-desktop.sh', '使用说明.txt'):
        shutil.copy2(ROOT / 'packaging' / name, bundle / name)
    for name in ('start.sh', 'install-desktop.sh'):
        (bundle / name).chmod(0o755)
    copy_release_source(bundle / 'source/Piper_sdk_ui')
    licenses = bundle / 'LICENSES'
    licenses.mkdir(exist_ok=True)
    info = dict(application='Piper Control', version=VERSION, architecture='amd64',
                target='Ubuntu 22.04 x86_64', python=sys.version,
                built_utc=datetime.now(timezone.utc).isoformat(), packages={})
    notices = ['Bundled component information; each component retains its own license.',
               'UI upstream: https://github.com/agilexrobotics/Piper_sdk_ui',
               'The upstream UI repository does not declare an overall license.',
               'Local UI source and build recipe are included under source/.', '']
    for name in PACKAGES:
        package = distribution(name)
        info['packages'][name] = package.version
        notices.append(f'{name} {package.version}: {package.metadata.get("License-Expression") or package.metadata.get("License") or "see package metadata"}')
        target = licenses / name
        target.mkdir(exist_ok=True)
        (target / 'METADATA').write_text(package.read_text('METADATA') or '', encoding='utf-8')
        for entry in package.files or []:
            if any(word in entry.name.lower() for word in ('license', 'copying', 'notice')):
                file = Path(package.locate_file(entry))
                if file.is_file():
                    shutil.copy2(file, target / entry.name)
    python_license = Path(sys.base_prefix) / 'lib/python3.10/LICENSE.txt'
    if python_license.exists():
        shutil.copy2(python_license, licenses / 'Python-LICENSE.txt')
    for name in ('GPL-3', 'LGPL-3', 'LGPL-2.1'):
        file = Path('/usr/share/common-licenses') / name
        if file.exists():
            shutil.copy2(file, licenses / name)
    sdk_url = distribution('piper_sdk').read_text('direct_url.json')
    if sdk_url:
        info['piper_sdk_source'] = json.loads(sdk_url)
    (bundle / 'BUILD-INFO.json').write_text(json.dumps(info, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    (bundle / 'THIRD-PARTY.txt').write_text('\n'.join(notices) + '\n', encoding='utf-8')
    # Smoke-test the frozen binary before creating the deliverable archives.
    subprocess.run([str(bundle / 'PiperControl'), '--self-test'], check=True,
                   env={**os.environ, 'QT_QPA_PLATFORM': 'offscreen'}, cwd='/tmp')
    archive = DIST / f'PiperControl-{VERSION}-ubuntu22.04-x86_64.tar.gz'
    with tarfile.open(archive, 'w:gz') as tar:
        tar.add(bundle, arcname='PiperControl')
    stage = WORK / 'deb-root'
    if stage.exists():
        shutil.rmtree(stage)
    (stage / 'DEBIAN').mkdir(parents=True)
    shutil.copytree(bundle, stage / 'opt/piper-control', symlinks=True)
    bin_dir = stage / 'usr/bin'
    bin_dir.mkdir(parents=True)
    launcher = bin_dir / 'piper-control'
    launcher.write_text('#!/bin/sh\nexec /opt/piper-control/start.sh "$@"\n')
    launcher.chmod(0o755)
    desktop_dir = stage / 'usr/share/applications'
    desktop_dir.mkdir(parents=True)
    shutil.copy2(ROOT / 'packaging/piper-control.desktop', desktop_dir)
    size = sum(p.stat().st_size for p in bundle.rglob('*') if p.is_file()) // 1024
    control = (f'Package: piper-control\nVersion: {VERSION}\nSection: science\nPriority: optional\n'
               f'Architecture: amd64\nInstalled-Size: {size}\n'
               'Maintainer: Piper Control local build <local-build@localhost>\n'
               f'Depends: {DEPENDENCIES}\n'
               'Description: Chinese Piper robotic arm CAN control panel\n'
               ' Bundled Python runtime, PyQt5 and piper_sdk V3 for Ubuntu 22.04 amd64.\n')
    (stage / 'DEBIAN/control').write_text(control, encoding='utf-8')
    deb = DIST / f'piper-control_{VERSION}_amd64.deb'
    run('dpkg-deb', '--root-owner-group', '--build', stage, deb)
    run('desktop-file-validate', desktop_dir / 'piper-control.desktop')
    hashes = []
    for file in (archive, deb):
        digest = hashlib.sha256()
        with file.open('rb') as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b''):
                digest.update(block)
        hashes.append(f'{digest.hexdigest()}  {file.name}')
    (DIST / 'SHA256SUMS').write_text('\n'.join(hashes) + '\n')
    print('\nBuilt:', archive, deb, sep='\n')


if __name__ == '__main__':
    main()
