"""运行环境：缺什么自动装什么，用户不用懂 Python / Node。只用标准库，任何 Python 3.8+ 都能跑。

  hpd setup              装好全部环境并自检（可反复运行，已装好的会跳过）
  hpd doctor             只检查，不安装
  hpd build.py ...       用合适的 Python / Node 运行本目录的脚本（.py / .mjs 都行，也可以是别处的脚本路径）
  hpd python ... / hpd node ...   直接用那个 Python / Node

（hpd = scripts/hpd.cmd（Windows）或 bash scripts/hpd（macOS / Linux / Git Bash））
每个 .py 脚本开头也调用 ensure()：直接 python scripts/x.py 时缺包会自动装好再继续跑。

东西都装在 用户目录/.house-plan-designer（环境变量 HPD_HOME 可改），不要管理员权限，不改系统的 Python / Node / PATH；删掉这个文件夹就是卸载。
HPD_NO_AUTO=1：不自动安装，只报缺什么。
"""
import ast, hashlib, importlib.util, json, os, platform, re, shutil, struct, subprocess, sys, tarfile, tempfile, time, zipfile
import urllib.parse, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.abspath(os.environ.get('HPD_HOME') or os.path.join(os.path.expanduser('~'), '.house-plan-designer'))
WIN = os.name == 'nt'
REQ = os.path.join(HERE, 'requirements.txt')
MODS = {'numpy': 'numpy', 'PIL': 'pillow', 'cv2': 'opencv', 'scipy': 'scipy', 'fitz': 'pymupdf', 'ezdxf': 'ezdxf', 'pypdf': 'pypdf'}
PROBE = 'import ' + ', '.join(MODS)
INDEXES = ['https://pypi.org/simple', 'https://mirrors.aliyun.com/pypi/simple', 'https://mirrors.cloud.tencent.com/pypi/simple']


class EnvError(Exception):
    """给用户看的话：发生了什么 + 怎么办"""


def say(*a):
    msg = ' '.join(str(x) for x in a)
    print(msg, file=sys.stderr, flush=True)
    log(msg)


def log(msg):
    try:
        os.makedirs(HOME, exist_ok=True)
        with open(os.path.join(HOME, 'setup.log'), 'a', encoding='utf-8') as f: f.write(time.strftime('%F %T ') + msg.rstrip() + '\n')
    except OSError: pass


def child_env():
    e = dict(os.environ, PYTHONUTF8='1', PYTHONIOENCODING='utf-8')
    for k in ('PYTHONHOME', 'PYTHONPATH'): e.pop(k, None)  # 别的软件设的，会让独立的 Python 找错库
    return e


def quiet(cmd, timeout=120):
    """跑一条命令，返回 (退出码, 输出)；起不来返回 (-1, 原因)"""
    try:
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, timeout=timeout, env=child_env())
        return r.returncode, r.stdout.decode('utf-8', 'replace').strip()
    except (OSError, subprocess.TimeoutExpired) as ex: return -1, str(ex)


# ---------- 找现成的 ----------
def plat():
    m = platform.machine().lower(); arm = m in ('arm64', 'aarch64')
    if WIN: return 'win-x64'  # ARM 版 Windows 能跑 x64 程序，而 opencv 没有 ARM 版
    if sys.platform == 'darwin': return 'mac-' + ('arm64' if arm else 'x64')
    return 'linux-' + ('arm64' if arm else 'x64')


def runtime():
    d = {}
    with open(os.path.join(HERE, 'runtime.txt'), encoding='utf-8') as f:
        for l in f:
            p = l.split()
            if p and p[0] != '#': d[p[0]] = p[1:]
    return d


def missing(mods=MODS):
    def has(m):
        try: return importlib.util.find_spec(m) is not None
        except (ImportError, ValueError): return False
    return [m for m in mods if not has(m)]


def py_portable(): return os.path.join(HOME, 'python', 'python.exe' if WIN else 'bin/python3')
def py_venv(): return os.path.join(HOME, 'venv', 'Scripts/python.exe' if WIN else 'bin/python')
def req_id():
    with open(REQ, 'rb') as f: return hashlib.sha256(f.read().replace(b'\r\n', b'\n')).hexdigest()[:16]


def private_python():
    """装好且能用的独立 Python；没有返回 None"""
    try:
        with open(os.path.join(HOME, 'ready.json'), encoding='utf-8') as f: r = json.load(f)
        p = os.path.join(HOME, r['python'])
        if r['req'] == req_id() and os.path.isfile(p) and quiet([p, '-c', 'import numpy'])[0] == 0: return p
    except (OSError, ValueError, KeyError): pass
    return None


def find_node():
    """(路径, 版本)：独立的优先，其次系统里 18 以上的"""
    for p in (os.path.join(HOME, 'node', 'node.exe' if WIN else 'node'), shutil.which('node')):
        if p and os.path.isfile(p):
            c, o = quiet([p, '--version'], 30); m = re.match(r'v(\d+)', o)
            if c == 0 and m and int(m[1]) >= 18: return p, o
    return None, None


def find_browser(node):
    js = "import(process.argv[1]).then(async m=>{const fs=await import('fs');console.log(m.chromeCandidates().find(f=>{try{return fs.statSync(f).isFile()}catch{return false}})||'')})"
    c, o = quiet([node, '-e', js, 'file:///' + urllib.parse.quote(os.path.join(HERE, 'browser.mjs').replace('\\', '/').lstrip('/'))], 60)
    if c: log(o)
    return o.splitlines()[-1] if c == 0 and o else ''


# ---------- 下载和安装 ----------
def ssl_ctx():
    import ssl
    c = ssl.create_default_context()
    if not WIN and not c.get_ca_certs():
        try:
            from pip._vendor import certifi
            c.load_verify_locations(certifi.where())
        except Exception: pass
    return c


def fetch(name, urls, sha, dest):
    """挨个来源下载，校验值对上才算数；太慢就换下一个"""
    errs = []
    for i, u in enumerate(urls):
        host = urllib.parse.urlsplit(u).netloc
        try:
            h, n, t0, shown = hashlib.sha256(), 0, time.time(), -1
            with urllib.request.urlopen(urllib.request.Request(u, headers={'User-Agent': 'curl/8'}), timeout=25, context=ssl_ctx()) as r, open(dest, 'wb') as f:
                total = int(r.headers.get('Content-Length') or 0)
                while True:
                    b = r.read(1 << 17)
                    if not b: break
                    f.write(b); h.update(b); n += len(b); dt = time.time() - t0
                    if total and n * 4 // total != shown: shown = n * 4 // total; say(f'  {name}：{n / 1e6:.0f} / {total / 1e6:.0f} MB')
                    if dt > 30 and n / dt < 40000 and i + 1 < len(urls): raise OSError('太慢，换一个来源')
            if h.hexdigest() != sha: raise OSError('文件校验不对（没下完整，或被网络篡改）')
            return
        except Exception as ex: errs.append(f'{host}：{ex}'); say(f'  从 {host} 下载没成功（{ex}）')
    raise EnvError(f'{name}下载失败。多半是网络问题：检查能不能上网，公司网络或代理软件可能拦截了下载，换个网络（比如手机热点）再运行一次。\n  ' + '\n  '.join(errs))


def swap(new, old):
    """把装好的新目录换上去（旧的先挪开）"""
    if os.path.exists(old):
        bak = old + '.old'; shutil.rmtree(bak, ignore_errors=True)
        try: os.replace(old, bak)
        except OSError: raise EnvError(f'旧环境正在被使用，换不掉：{old}\n关掉正在运行的脚本（或重启电脑）后再运行一次。')
        shutil.rmtree(bak, ignore_errors=True)
    for k in range(20):
        try: os.replace(new, old); return
        except OSError:  # 杀毒软件正在扫刚解压的文件
            if k == 19: raise
            time.sleep(.5)


def get_python():
    R = runtime(); sha, fn = R['python-' + plat()]; rel = R['python-release'][0]; q = urllib.parse.quote(fn)
    say('正在下载 Python（22~31 MB）…')
    with tempfile.TemporaryDirectory(dir=HOME, prefix='tmp-') as t:
        a = os.path.join(t, 'python.tar.gz')
        fetch('Python', [f'https://registry.npmmirror.com/-/binary/python-build-standalone/{rel}/{q}', f'https://github.com/astral-sh/python-build-standalone/releases/download/{rel}/{q}'], sha, a)
        with tarfile.open(a) as z: z.extractall(t)
        swap(os.path.join(t, 'python'), os.path.join(HOME, 'python'))
    return py_portable()


def get_node():
    R = runtime(); sha, fn = R['node-' + plat()]; v = R['node-version'][0]
    say('正在下载 Node（自动检查网页要用，约 36~55 MB）…')
    with tempfile.TemporaryDirectory(dir=HOME, prefix='tmp-') as t:
        a = os.path.join(t, fn)
        fetch('Node', [f'https://registry.npmmirror.com/-/binary/node/{v}/{fn}', f'https://nodejs.org/dist/{v}/{fn}'], sha, a)
        d = os.path.join(t, 'node'); os.mkdir(d); out = os.path.join(d, 'node.exe' if WIN else 'node'); base = re.sub(r'\.(zip|tar\.gz)$', '', fn)
        # 只要主程序：puppeteer-core 已经打包在 vendor/ 里，用不到 npm
        if WIN:
            with zipfile.ZipFile(a) as z, z.open(base + '/node.exe') as s, open(out, 'wb') as f: shutil.copyfileobj(s, f)
        else:
            with tarfile.open(a) as z, open(out, 'wb') as f: shutil.copyfileobj(z.extractfile(base + '/bin/node'), f)
            os.chmod(out, 0o755)
        swap(d, os.path.join(HOME, 'node'))


def rank_indexes():
    """同时试各个 pip 源，谁先响应用谁（国内外都不用手工换源）"""
    import threading
    t = {}
    def probe(u):
        t0 = time.time()
        try:
            with urllib.request.urlopen(urllib.request.Request(u + '/ezdxf/', headers={'User-Agent': 'pip/24'}), timeout=8, context=ssl_ctx()) as r: r.read()
            t[u] = time.time() - t0
        except Exception as ex: log(f'{u} {ex}')
    th = [threading.Thread(target=probe, args=(u,), daemon=True) for u in INDEXES]
    for x in th: x.start()
    for x in th: x.join(10)
    d = dict(t); return sorted(INDEXES, key=lambda u: d.get(u, 99))


def pip_install(py):
    say('正在安装识图和 CAD 组件（约 170 MB，装好占 600 MB，视网速 1~10 分钟）…')
    last = ''
    for u in rank_indexes():
        say('  来源：' + urllib.parse.urlsplit(u).netloc)
        c, last = quiet([py, '-m', 'pip', 'install', '--no-input', '--disable-pip-version-check', '--no-warn-script-location', '--break-system-packages', '--only-binary', ':all:', '--require-hashes',
                         '--timeout', '30', '--retries', '2', '--index-url', u, '-r', REQ], 1800)
        log(last)
        if c == 0: return
        say('  没装成，换一个来源再试')
    tail = '\n  '.join(l for l in last.splitlines() if 'ERROR' in l or 'error' in l)[-600:]
    if 'No space left' in last or 'Errno 28' in last: raise EnvError('磁盘空间不够：需要大约 1 GB，清理后再运行一次。')
    raise EnvError('组件安装失败。先检查网络再运行一次；还不行就把下面这几行和日志发给 AI 助手看。\n  ' + tail)


def verify(py):
    c, o = quiet([py, '-c', PROBE], 300)
    if c == 0: return
    log(o)
    if 'DLL load failed' in o: raise EnvError('Windows 缺少微软的 VC++ 运行库。用浏览器打开 https://aka.ms/vs/17/release/vc_redist.x64.exe ，装好后再运行一次。\n  （Windows N / KN 版还要在“可选功能”里加“媒体功能包”）\n  ' + o.splitlines()[-1])
    raise EnvError('组件装上了但不能用：' + (o.splitlines() or ['没有输出'])[-1])


class Lock:
    """两个脚本同时发现缺环境时，只让一个装，另一个等。用系统的文件锁：装到一半关掉窗口也会自动放开"""
    def __init__(self): self.p = os.path.join(HOME, 'setup.lock')
    def __enter__(self):
        try: os.makedirs(HOME, exist_ok=True)
        except OSError as ex: raise EnvError(f'不能在这里写文件：{HOME}（{ex}）\n设置环境变量 HPD_HOME 换一个能写的文件夹。')
        self.f = open(self.p, 'a+b'); told = False
        while True:
            try:
                self.f.seek(0)
                if WIN: import msvcrt; msvcrt.locking(self.f.fileno(), msvcrt.LK_NBLCK, 1)
                else: import fcntl; fcntl.flock(self.f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return self
            except OSError:
                if not told: say('另一个窗口正在安装环境，等它装完…'); told = True
                time.sleep(1)
    def __exit__(self, *a): self.f.close()


def install_python():
    """装独立的 Python 环境，返回它的路径"""
    with Lock():
        p = private_python()
        if p: return p
        for d in os.listdir(HOME):  # 上次装到一半被关掉留下的
            if d.startswith('tmp-'): shutil.rmtree(os.path.join(HOME, d), ignore_errors=True)
        if shutil.disk_usage(HOME).free < 1e9: raise EnvError(f'磁盘空间不够：{HOME} 所在的盘至少要留 1 GB。')
        tries = []
        v = sys.version_info
        if os.path.isfile(py_portable()) and quiet([py_portable(), '-c', 'import pip'])[0] == 0: tries.append(py_portable)
        elif (3, 10) <= v[:2] <= (3, 12) and struct.calcsize('P') == 8 and sys.implementation.name == 'cpython': tries.append(make_venv)  # 有合适的 Python 就不用再下载一个
        tries.append(get_python)
        for i, f in enumerate(tries):
            try:
                p = f(); pip_install(p); verify(p); break
            except (EnvError, OSError, subprocess.SubprocessError) as ex:
                if i + 1 == len(tries): raise ex if isinstance(ex, EnvError) else EnvError(f'安装时出错：{ex}')
                say(f'  这样装不成（{str(ex).splitlines()[0]}），改用独立的 Python')
        with open(os.path.join(HOME, 'ready.json'), 'w', encoding='utf-8') as fo: json.dump({'python': os.path.relpath(p, HOME), 'req': req_id()}, fo)
        return p


def make_venv():
    say('正在准备独立的 Python 环境…')
    d = os.path.join(HOME, 'venv'); shutil.rmtree(d, ignore_errors=True)
    c, o = quiet([getattr(sys, '_base_executable', None) or sys.executable, '-m', 'venv', d], 300)
    if c: log(o); raise EnvError('系统自带的 Python 建不了独立环境')
    return py_venv()


def install_node():
    with Lock():
        if not find_node()[0]: get_node()
    n, v = find_node()
    if not n: raise EnvError('Node 装上了但运行不了，可能被杀毒软件拦截：在杀毒软件里放行 ' + os.path.join(HOME, 'node'))
    return n


# ---------- 给脚本用 ----------
def needs(path, seen=None):
    """这个脚本（连同它引用的本目录模块）用到哪些组件：(一开始就要的, 用到某些功能才要的)"""
    seen = set() if seen is None else seen
    if path in seen: return set(), set()
    seen.add(path); must, may = set(), set()
    try:
        with open(path, encoding='utf-8') as f: tree = ast.parse(f.read())
    except (OSError, SyntaxError, ValueError): return must, may
    top = set(map(id, tree.body))
    for n in ast.walk(tree):
        names = [a.name for a in n.names] if isinstance(n, ast.Import) else [n.module] if isinstance(n, ast.ImportFrom) and n.module else []
        for m in {x.split('.')[0] for x in names}:
            if m in MODS: (must if id(n) in top else may).add(m)
            elif os.path.isfile(os.path.join(HERE, m + '.py')) and m != 'hpdenv':
                a, b = needs(os.path.join(HERE, m + '.py'), seen); (must if id(n) in top else may).update(a); may.update(b)
    return must, may - must


def fail(ex):
    say('\n【环境还没准备好】\n  ' + str(ex) + f'\n  安装日志：{os.path.join(HOME, "setup.log")}'); sys.exit(3)


_done = False
def ensure():
    """脚本开头调用：缺组件就自动装好，换成装好的 Python 把同一条命令重新跑一遍"""
    global _done
    if _done: return
    _done = True
    for s in (sys.stdout, sys.stderr):  # 中文 Windows 上输出被别的程序接走时默认是 GBK，遇到 ㎡ ✗ 会直接报错
        try:
            if not s.isatty(): s.reconfigure(encoding='utf-8', errors='replace')
        except (AttributeError, ValueError): pass
    main = getattr(sys.modules.get('__main__'), '__file__', None)
    if not main: return
    must, may = needs(os.path.abspath(main)); lack = missing(must | may)
    if not lack: return
    blocked = [m for m in lack if m in must]
    p = private_python()
    if not p or os.path.normcase(os.path.abspath(p)) == os.path.normcase(os.path.abspath(sys.executable)):
        if os.environ.get('HPD_NO_AUTO'):
            if blocked: fail('缺少组件：' + '、'.join(MODS[m] for m in blocked) + '。运行 hpd setup 自动安装。')
            return
        say('第一次使用，缺少组件：' + '、'.join(MODS[m] for m in lack) + '。自动安装，只装这一次。')
        try: p = install_python()
        except EnvError as ex:
            if blocked: fail(ex)
            say('  没装成，先继续；用到 ' + '、'.join(MODS[m] for m in lack) + ' 的功能会用不了。'); return
    sys.exit(subprocess.call([p, os.path.abspath(main)] + sys.argv[1:], env=child_env()))


def pick_python():
    return sys.executable if not missing() else private_python() or install_python()


def run(args):
    a, rest = args[0], args[1:]
    if a == 'python': cmd = [pick_python()] + rest
    elif a == 'node': cmd = [find_node()[0] or install_node()] + rest
    else:
        f = next((x for x in (a, os.path.join(HERE, a), os.path.join(os.path.dirname(HERE), a)) if os.path.isfile(x)), None)
        if not f: print(f'找不到脚本：{a}', file=sys.stderr); return 2
        if f.endswith('.py'): cmd = [pick_python(), f] + rest
        elif f.endswith(('.mjs', '.js')): cmd = [find_node()[0] or install_node(), f] + rest
        else: print(f'只能运行 .py 和 .mjs：{a}', file=sys.stderr); return 2
    try: return subprocess.call(cmd, env=child_env())
    except KeyboardInterrupt: return 130


BROWSER_HELP = {'darwin': '到 https://www.google.cn/chrome/ 下载安装 Chrome（装好后不用设置）。', 'win32': '到 https://www.microsoft.com/zh-cn/edge 安装 Edge，或安装 Chrome（装好后不用设置）。'}


def doctor():
    ok = True
    def row(good, name, detail):
        nonlocal ok; ok &= bool(good); say(('[正常] ' if good else '[缺少] ') + name + '：' + detail)
    say('运行环境检查')
    lack = missing(); p = sys.executable if not lack else private_python()
    if p:
        c, o = quiet([p, '-c', PROBE], 300); row(c == 0, '识图和 CAD 组件', p if c == 0 else (o.splitlines() or ['不能用'])[-1])
    else: row(False, '识图和 CAD 组件', '缺 ' + '、'.join(MODS[m] for m in lack))
    n, v = find_node(); row(n, 'Node（自动检查网页用）', f'{v}  {n}' if n else '没有，或版本低于 18')
    b = find_browser(n) if n else ''
    if n: row(b, '浏览器', b or '没找到 Chrome / Edge。' + BROWSER_HELP.get(sys.platform, '装一个 chromium，例如 sudo apt install chromium。'))
    return ok


def selftest():
    """用自带的示例户型真的走一遍：生成网页 → 打开检查"""
    say('正在用示例户型试跑一遍…')
    with tempfile.TemporaryDirectory(prefix='hpd-') as t:
        h = os.path.join(t, 'demo.html'); n = find_node()[0]
        c, o = quiet([pick_python(), os.path.join(HERE, 'build.py'), os.path.join(HERE, '..', 'reference', 'example-spec.json'), '-o', h, '--no-underlay'], 180)
        if c or not os.path.isfile(h): log(o); raise EnvError('示例网页没生成出来：' + (o.splitlines() or [''])[-1])
        c, o = quiet([n, os.path.join(HERE, 'check.mjs'), h, os.path.join(t, 'check')], 300)
        if c or not os.path.isfile(os.path.join(t, 'check', 'report.json')): log(o); raise EnvError('网页生成了，但浏览器打不开它：' + (o.splitlines() or [''])[-1])


def setup():
    t0 = time.time(); say('准备“户型装修设计器”的运行环境（装在 ' + HOME + '，不影响电脑上的其他软件）')
    if missing() and not private_python(): install_python()
    if not find_node()[0]: install_node()
    if not doctor(): raise EnvError('上面标着 [缺少] 的还没好，按后面的提示处理后再运行一次。')
    selftest()
    say(f'\n【全部就绪】（用时 {time.time() - t0:.0f} 秒）。现在可以回到 AI 助手，把户型图发给它了。')


def main():
    a = sys.argv[1:]
    for s in (sys.stdout, sys.stderr):
        try:
            if not s.isatty(): s.reconfigure(encoding='utf-8', errors='replace')
        except (AttributeError, ValueError): pass
    try:
        if a[:1] == ['setup']: setup()
        elif a[:1] == ['doctor']: sys.exit(0 if doctor() else 1)
        elif a: sys.exit(run(a))
        else: print(__doc__)
    except EnvError as ex: fail(ex)
    except KeyboardInterrupt: say('已取消，下次运行会接着装。'); sys.exit(130)


if __name__ == '__main__': main()
