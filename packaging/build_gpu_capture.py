#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Build the native D3D11 capture -> NVENC helper and stage its FFmpeg DLLs."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.request

ROOT = Path(__file__).resolve().parent.parent
HELPER_DIR = ROOT / 'native' / 'gpu_capture'
FFMPEG_TAG = 'master'
FFMPEG_URL = f'https://github.com/FFmpeg/FFmpeg/archive/refs/heads/{FFMPEG_TAG}.tar.gz'


def find_vcvars():
    program_files = os.environ.get('ProgramFiles(x86)', r'C:\Program Files (x86)')
    vswhere = Path(program_files) / 'Microsoft Visual Studio' / 'Installer' / 'vswhere.exe'
    candidates = []
    if vswhere.is_file():
        text = subprocess.check_output(
            [str(vswhere), '-latest', '-products', '*', '-requires',
             'Microsoft.VisualStudio.Component.VC.Tools.x86.x64', '-property', 'installationPath'],
            text=True, errors='ignore').strip()
        if text:
            candidates.append(Path(text.splitlines()[-1]) / 'VC' / 'Auxiliary' / 'Build' / 'vcvars64.bat')
    candidates += sorted(Path(program_files).glob(
        'Microsoft Visual Studio/*/*/VC/Auxiliary/Build/vcvars64.bat'))
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise RuntimeError('找不到 Visual Studio x64 编译环境（vcvars64.bat）。')


def ffmpeg_headers():
    root = ROOT / 'build' / 'ffmpeg' / 'FFmpeg-master'
    if not (root / 'libavcodec' / 'avcodec.h').is_file():
        archive = ROOT / 'build' / 'ffmpeg' / 'ffmpeg.tar.gz'
        archive.parent.mkdir(parents=True, exist_ok=True)
        if not archive.is_file():
            with urllib.request.urlopen(FFMPEG_URL, timeout=120) as response:
                archive.write_bytes(response.read())
        with tarfile.open(archive) as tar:
            tar.extractall(archive.parent)
    if not (root / 'libavcodec' / 'avcodec.h').is_file():
        raise RuntimeError('FFmpeg 头文件下载/解压失败。')
    return root


def av_libs_dir():
    import av
    path = Path(av.__file__).resolve().parent.parent / 'av.libs'
    if not path.is_dir():
        raise RuntimeError('PyAV 的 av.libs 目录不存在，先安装 requirements-windows-dev.txt。')
    return path


def generate_import_libs(avlibs, out, dumpbin, libexe):
    out.mkdir(parents=True, exist_ok=True)
    for base in ('avcodec-63', 'avfilter-12', 'avutil-61'):
        dlls = sorted(avlibs.glob(base + '-*.dll'))
        if not dlls:
            raise RuntimeError(f'找不到 {base} 的 DLL。')
        text = subprocess.check_output(
            [str(dumpbin), '/exports', str(dlls[0])], text=True, errors='ignore')
        names = []
        for line in text.splitlines():
            match = re.match(r'\s*\d+\s+[0-9A-Fa-f]+\s+[0-9A-Fa-f]+\s+([A-Za-z_][\w@?$]*)', line)
            if match and match.group(1) not in names:
                names.append(match.group(1))
        if not names:
            raise RuntimeError(f'无法读取 {dlls[0].name} 的导出表。')
        def_path = out / f'{base}.def'
        def_path.write_text('LIBRARY ' + base + '.dll\nEXPORTS\n' +
                            '\n'.join('    ' + name for name in names) + '\n', encoding='ascii')
        subprocess.check_call([str(libexe), '/nologo', '/machine:x64',
                               f'/def:{def_path}', f'/out:{out / (base + ".lib")}'])


def build():
    if sys.platform != 'win32':
        raise RuntimeError('原生 GPU 模块只能在 Windows x64 上构建。')
    vcvars = find_vcvars()
    avlibs = av_libs_dir()
    headers = ffmpeg_headers()
    compat = HELPER_DIR / 'compat'
    (compat / 'libavutil').mkdir(parents=True, exist_ok=True)
    (compat / 'libavutil' / 'avconfig.h').write_text(
        '#ifndef AVUTIL_AVCONFIG_H\n#define AVUTIL_AVCONFIG_H\n'
        '#define AV_HAVE_BIGENDIAN 0\n#define AV_HAVE_FAST_UNALIGNED 1\n'
        '#define AV_HAVE_INCOMPATIBLE_LIBAV_ABI 0\n#endif\n', encoding='ascii')
    tools = sorted(Path(vcvars).parents[3].glob(
        'VC/Tools/MSVC/*/bin/Hostx64/x64/dumpbin.exe'))
    if not tools:
        raise RuntimeError('找不到 MSVC x64 工具链。')
    toolchain = tools[-1].parent
    generate_import_libs(avlibs, ROOT / 'build' / 'ffmpeg' / 'lib',
                         toolchain / 'dumpbin.exe', toolchain / 'lib.exe')
    exe = HELPER_DIR / 'gpu_capture.exe'
    obj = HELPER_DIR / 'gpu_capture.obj'
    source = HELPER_DIR / 'gpu_capture.cpp'
    command = (
        f'call "{vcvars}" >nul && cl /nologo /O2 /EHsc /std:c++17 '
        f'/I"{compat}" /I"{headers}" /Fe:"{exe}" /Fo:"{obj}" "{source}" '
        f'/link /LIBPATH:"{ROOT / "build" / "ffmpeg" / "lib"}" '
        f'avcodec-63.lib avfilter-12.lib avutil-61.lib')
    subprocess.run(command, shell=True, check=True, cwd=ROOT)
    for base in ('avcodec-63', 'avfilter-12', 'avutil-61'):
        dll = next(avlibs.glob(base + '-*.dll'))
        shutil.copy2(dll, HELPER_DIR / (base + '.dll'))
    env = os.environ.copy()
    env['PATH'] = str(avlibs) + os.pathsep + str(HELPER_DIR) + os.pathsep + env.get('PATH', '')
    subprocess.run([str(exe), '--version'], check=True, env=env, stdout=subprocess.DEVNULL)
    return exe, [HELPER_DIR / f'{base}.dll' for base in ('avcodec-63', 'avfilter-12', 'avutil-61')]


if __name__ == '__main__':
    print(build())
