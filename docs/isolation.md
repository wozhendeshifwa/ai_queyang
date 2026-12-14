# 准备独立实验区

工具仅准备文件、核对起点和保护范围。它不会启动《缺氧》、寻找玩家存档、修改设置或处理 Steam 云冲突。以下全部使用一次性假档。只在已隔离环境使用经授权、确认保存完成且已停写的独立导出。不要把正式目录、正在保存的文件或真实账户资料交给这些命令。

## 用三字节假档复现

在仓库根目录用 Windows、PowerShell 和 CPython 3.12 运行。每次生成新临时区，保留清单以便复核。所有命令只用标准库。

```powershell
$env:PYTHONDONTWRITEBYTECODE = '1'
$demo = python -X utf8 -c "import tempfile; print(tempfile.mkdtemp(prefix='oni-demo-'))"
if ($LASTEXITCODE -ne 0 -or -not $demo) { throw '无法创建临时区' }
$root = Join-Path $demo 'lab'
$source = Join-Path $demo 'export.sav'
$scope = Join-Path $demo 'guest-reference'
New-Item -ItemType Directory -Path (Join-Path $scope 'auto_save') -ErrorAction Stop | Out-Null
[IO.File]::WriteAllBytes($source, [byte[]](97,98,99))
[IO.File]::WriteAllText((Join-Path $scope 'auto_save/snapshot.sav'), 'old')
[IO.File]::WriteAllText((Join-Path $scope 'kplayerprefs.yaml'), 'resume: old')
$before = python -X utf8 -m oni_ai.isolation fingerprint --protected $scope | ConvertFrom-Json
python -X utf8 -m oni_ai.isolation prepare $root --run-id pair1 --mode branch --source $source --protected $scope
$manifest = Join-Path $root 'pair1/manifest.json'
python -X utf8 -m oni_ai.isolation verify $manifest --source $source
python -X utf8 -m oni_ai.isolation preflight $manifest --source $source --protected $scope --before $before.sha256
python -X utf8 -m oni_ai.isolation prepare $root --run-id blank1 --mode sandbox --protected $scope
python -X utf8 -m oni_ai.isolation verify (Join-Path $root 'blank1/manifest.json')
python -X utf8 -m oni_ai.isolation compare --protected $scope --before $before.sha256
```

`pair1/control/snapshot.sav` 和 `pair1/variant/snapshot.sav` 的 SHA-256 都应为 `ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad`。空白沙盒有两个独立空目录。初始复核应返回 `ok=true`，保护范围应为 `unchanged`。文件检查通过时仍有 `can_launch=false`。

如需在这次演示里观察副本互不影响，可继续执行下列命令。改写后再次复核初始清单应得到 `snapshot_changed`、退出码 2。对照和来源仍是 `abc`，保护范围仍为 `unchanged`。

```powershell
[IO.File]::WriteAllText((Join-Path $root 'pair1/variant/snapshot.sav'), 'other')
[IO.File]::ReadAllText((Join-Path $root 'pair1/control/snapshot.sav'))
[IO.File]::ReadAllText($source)
python -X utf8 -m oni_ai.isolation verify $manifest --source $source
python -X utf8 -m oni_ai.isolation compare --protected $scope --before $before.sha256
```

## 使用约定

- `prepare_experiment(root, *, run_id, mode, source=None, protected=())` 接受字符串或 Path。成功返回 `run_id`、`mode`、`source_sha256`、`files`、`control_dir`、`variant_dir` 和 `manifest` 等字段。后面三个为本地路径，不要外发。CLI 只输出相对清单名、相对文件名和脱敏字段。使用不含身份信息的实验号，限 1 至 64 个 ASCII 字母、数字、下划线和短横线，首位为字母或数字。保留设备名和常见存档、同步目录名禁用。
- `root` 的父目录须已存在。首次使用新目录或空目录，后续核对绑定本地目录身份的标记。保护范围请显式传入所有相关路径，CLI 逐项重复 `--protected`。工作区、独立导出和保护范围须分开。工具会拒绝路径越界、网络盘、重解析点、硬链接、短名别名和已知高风险名称，无法自动识别所有自定义同步目录。
- `sandbox` 不接收来源。空目录供独立宿主后续建世界。`branch` 必须显式选择非空快照。仅读取字节，不解析存档。Windows 检查写入句柄、文件身份、长度、修改时间、链接数和 SHA-256。逐级持有目标目录句柄、独占新建两份文件、落盘后复核，并在最后独占新建清单。文件稳定不能证明内容在游戏中有效。
- `verify_experiment(manifest, *, source=None)` 检查未使用的起点和结构。给出独立导出会同时核对来源。工作副本一旦消耗就不能再作为未使用起点。未完成、已被修改或不明的目录全部保留，旧编号重试会拒绝。查明失败原因后改用新编号，根标记受损时改用新的空根。不要自动修复、覆盖或清理现场。
- `fingerprint_protected(paths)` 两次只读扫描同一来宾内显式指定的目录和文件，包含自动档、偏好、继续目标等受保护样本。记录文件内容、目录结构、身份和修改时间的汇总指纹，不输出路径和文件内容。`compare_protected(before, paths)` 接收此前的指纹字典或其 `sha256`。同一系统、同一组路径、同一拼写下对比。遗漏范围、临时改动后还原、注册表、进程或网络活动无法只凭前后指纹排除。
- `native_preflight(manifest, *, protected=(), before=None, source=None)` 必须提供先前基线、非空保护范围，分支还须提供导出。返回 `experiment`、`scope` 等实测文件证据和 `requires_host_checks`。CLI 成功退出及 `ok` 仅说明文件检查结果。标记、清单、指纹和自报 JSON 均无授权能力。单独断网、改名或提供一份声明无法放行。
- `prepare_experiment` 和 `fingerprint_protected` 的拒绝抛出 ValueError 或 OSError。其余复核函数检查失败返回 `ok=false` 和 `reason`。CLI 失败返回 JSON 和非零退出码。路径和私有内容不要写进公开报告。

## 验证边界

```powershell
python -X utf8 -m unittest discover -s tests -p "test_isolation*.py" -v
```

合成样本测试覆盖同名文件、独立改写、来源正在写入、复制中变动、目录联接、改名抢换、短路径、硬链接、进程中断、重试、清单篡改与保护范围变化。受限环境不允许创建测试链接或卷不支持短名时，检查跳过项，需另在支持这些能力的临时区验证。

原生实验仍须由独立宿主核对只读导入、独占磁盘和进程、挂载、平台身份、云同步、网络及设备重定向、版本、偏好和注册表。启动前取证，运行期间持续核查，失效即停止。先用一次性来宾新档验证自然自动保存轮换、正常退出与中断重开、继续目标及无回传。以上命令不提供原生验收证据。
