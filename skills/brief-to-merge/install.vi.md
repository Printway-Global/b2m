# Cài brief-to-merge (`/b2m`)

[English](install.md)

Cài **một lần trên mỗi máy**. Dán một khối lệnh, thấy đúng chữ ghi ở dòng **Thấy khi đạt** rồi mới sang khối sau.
Trang này dành cho một máy chỉ có Claude Code. Codex và Antigravity CLI là tuỳ chọn, ở cuối trang.

**Cần có trước:** tài khoản dùng được Claude Code.

**Khối nào là của bạn:**
- **Mac** → các khối ghi **Mac**, dán trong ứng dụng Terminal (Command + phím cách, gõ `Terminal`, Enter).
- **Windows 10 hoặc 11** → các khối ghi **Windows**, dán trong cửa sổ PowerShell thường (phím Windows, gõ `PowerShell`, Enter; **không** cần
  "Run as administrator"). Không cần WSL hay Ubuntu.
- **Ubuntu** → làm khối W4 ở cuối trang trước, rồi các khối ghi **Mac** từ bước 2.

Khối không ghi tên máy thì giống nhau ở mọi máy.

## Bước 1: công cụ nền
**Mac**
```bash
xcode-select --install
```
Bấm Install ở cửa sổ hiện ra và chờ xong. Báo `already installed` là máy đã có. Lệnh này cài sẵn `git` và `python3`.

**Windows**
```powershell
winget install -e --id Git.Git --source winget --accept-package-agreements --accept-source-agreements
winget install -e --id Python.Python.3.13 --source winget --accept-package-agreements --accept-source-agreements
```
**Git cần quyền quản trị:** Windows hỏi một lần, bấm Yes (máy công ty có thể phải nhờ bộ phận IT). Python chỉ cài cho tài khoản của bạn.
Báo `already installed` là máy đã có. Git mang theo Git Bash, Claude Code dùng nó để chạy lệnh.
**Thấy khi đạt:** hai lần `Successfully installed`. Máy báo `winget` is not recognized thì cài "App Installer" từ Microsoft Store.

## Bước 2: Claude Code và bun
Các lệnh này tải và chạy trình cài chính thức, không cần quyền quản trị.

**Mac**
```bash
curl -fsSL https://claude.ai/install.sh | bash
curl -fsSL https://bun.sh/install | bash
```
**Windows**
```powershell
winget install -e --id Oven-sh.Bun --source winget --accept-package-agreements --accept-source-agreements
irm https://claude.ai/install.ps1 | iex
```
**Đóng cửa sổ, mở lại**, rồi kiểm.

**Mac**
```bash
for t in git python3 bun claude; do command -v $t >/dev/null && echo "CÓ $t" || echo "THIẾU $t"; done; python3 --version
```
**Windows**
```powershell
foreach ($t in 'git', 'python', 'bun', 'claude') { if (& { try { & $t --version 2>$null } catch {} }) { "CÓ $t" } else { "THIẾU $t" } }; python --version
```
**Thấy khi đạt:** bốn dòng `CÓ`, và Python từ 3.9 trở lên.

Vẫn thiếu thứ gì thì xem bảng "Khi gặp lỗi".

## Bước 3: đăng nhập và khai tên
```
claude
```
Đăng nhập theo hướng dẫn trên màn hình (trình duyệt không tự mở thì chép đường link hiện ra và mở bằng tay), rồi gõ `/exit`.

Khai tên để máy ghi vào lịch sử thay đổi: sửa phần trong ngoặc kép trước khi bấm Enter. Máy đã từng khai cho git thì bỏ qua.
```
git config --global user.name "Tên của bạn"
git config --global user.email "email@example.com"
```

## Bước 4: cài gói
Dùng cặp khối đầu tiên. Bạn nhận được file zip chứ không phải địa chỉ kho thì dùng mục "Cài từ file zip" bên dưới.

**Mac**
```bash
(
  set -e
  R=~/.local/share/b2m
  L=~/.claude/skills/brief-to-merge
  if [ -e "$R/skills/brief-to-merge" ] && [ "$(cd -P "$L" 2>/dev/null && pwd)" = "$(cd -P "$R/skills/brief-to-merge" && pwd)" ]; then
    echo "CÀI GÓI: ĐẠT $(cat "$L/VERSION") (đã có sẵn, không đổi gì; muốn bản mới hơn xem mục Cập nhật)"
    exit 0
  fi
  if [ -e "$L" ] || [ -L "$L" ]; then
    S="$(date +%Y%m%d-%H%M%S)"
    echo "ĐÃ CÓ một bản b2m trên máy: không ghi đè, dừng."
    echo "1) Cất bản cũ bằng lệnh này, rồi dán lại khối bước 4:"
    echo "     mv ~/.claude/skills/brief-to-merge ~/b2m-old-$S"
    echo "2) Khi muốn quay về bản cũ, chạy lần lượt hai lệnh:"
    echo "     mv ~/.claude/skills/brief-to-merge ~/b2m-new-$S"
    echo "     mv ~/b2m-old-$S ~/.claude/skills/brief-to-merge"
    exit 1
  fi
  HAD=""; if [ -e "$R" ]; then HAD=1; fi
  if [ ! -e "$R" ]; then git clone -q https://github.com/Printway-Global/b2m.git "$R"; fi
  cd "$R"
  OLD="$(git rev-parse HEAD)"
  git fetch -q --tags origin
  TAG="$(git tag --sort=-v:refname | grep -E '^v[0-9]+[.][0-9]+[.][0-9]+$' | head -1)"
  if [ -z "$TAG" ]; then echo "Kho chưa có tag phát hành nào: chưa cài gì."; exit 1; fi
  git checkout -q --detach "$TAG"
  if [ -n "$HAD" ] && [ "$(git rev-parse HEAD)" != "$OLD" ]; then
    echo "Thư mục này trước đó ở phiên bản khác. Muốn quay về phiên bản đó, chạy:"
    echo "     git -C ~/.local/share/b2m checkout --detach $OLD"
  fi
  mkdir -p ~/.claude/skills
  ln -s "$R/skills/brief-to-merge" "$L"
  echo "CÀI GÓI: ĐẠT $(cat "$L/VERSION")"
)
```
**Windows**
```powershell
& {
  $ErrorActionPreference = 'Stop'
  $R = "$HOME\.local\share\b2m"
  $S = "$R\skills\brief-to-merge"
  $L = "$HOME\.claude\skills\brief-to-merge"
  function Run-Git { git @args; if ($LASTEXITCODE) { throw "git $($args -join ' '): không chạy được, chưa cài gì" } }
  $old = Get-Item $L -Force -ErrorAction SilentlyContinue
  if ($old -and $old.LinkType -eq 'Junction' -and @($old.Target)[0] -eq $S -and (Test-Path "$S\VERSION")) {
    "CÀI GÓI: ĐẠT $(Get-Content "$S\VERSION") (đã có sẵn, không đổi gì; muốn bản mới hơn xem mục Cập nhật)"
    return
  }
  if ($old) {
    $D = Get-Date -Format 'yyyyMMdd-HHmmss'
    "ĐÃ CÓ một bản b2m trên máy: không ghi đè, dừng."
    "1) Cất bản cũ bằng lệnh này, rồi dán lại khối bước 4:"
    "     Move-Item `"$L`" `"$HOME\b2m-old-$D`""
    "2) Khi muốn quay về bản cũ, chạy lần lượt hai lệnh:"
    "     Move-Item `"$L`" `"$HOME\b2m-new-$D`""
    "     Move-Item `"$HOME\b2m-old-$D`" `"$L`""
    return
  }
  $had = Test-Path $R
  if (-not $had) { Run-Git clone -q https://github.com/Printway-Global/b2m.git $R }
  $before = Run-Git -C $R rev-parse HEAD
  Run-Git -C $R fetch -q --tags origin
  $tag = Run-Git -C $R tag --sort=-v:refname | Where-Object { $_ -match '^v\d+\.\d+\.\d+$' } | Select-Object -First 1
  if (-not $tag) { "Kho chưa có tag phát hành nào: chưa cài gì."; return }
  Run-Git -C $R checkout -q --detach $tag
  if ($had -and (Run-Git -C $R rev-parse HEAD) -ne $before) {
    "Thư mục này trước đó ở phiên bản khác. Muốn quay về phiên bản đó, chạy:"
    "     git -C `"$R`" checkout --detach $before"
  }
  New-Item -ItemType Directory -Force "$HOME\.claude\skills" | Out-Null
  New-Item -ItemType Junction -Path $L -Target $S | Out-Null
  "CÀI GÓI: ĐẠT $(Get-Content "$L\VERSION")"
}
```
**Thấy khi đạt:** `CÀI GÓI: ĐẠT` kèm số phiên bản.

Khối tải kho về `.local/share/b2m` trong thư mục nhà của bạn, chọn bản phát hành mới nhất và đặt liên kết vào thư mục skill của Claude Code (trên
Windows liên kết là junction, không cần quyền quản trị). Chạy lại lần nữa cũng không đổi gì. Nếu thư mục skill đang có một bản b2m khác, khối dừng, in lệnh
cất bản đó và lệnh quay về; chép lại các lệnh đó trước khi đóng cửa sổ.

### Cài từ file zip
Lưu file zip vào thư mục Downloads (Tải xuống). Giữ nguyên tên file, ví dụ `b2m-0.2.4.zip`; bản khác thì sửa tên trong khối.
Safari có thể tự giải nén và chuyển file zip vào Thùng rác: đưa file zip trở lại Downloads trước.

**Mac**
```bash
(
  set -e
  Z=~/Downloads/b2m-0.2.4.zip
  R=~/.local/share/"$(basename "$Z" .zip)"
  L=~/.claude/skills/brief-to-merge
  if [ -e "$L" ] && [ ! -L "$L" ]; then
    echo "Máy ĐÃ CÓ một thư mục b2m: không đổi gì. Cất nó bằng lệnh này, rồi dán lại khối:"
    echo "     mv ~/.claude/skills/brief-to-merge ~/b2m-old-$(date +%Y%m%d-%H%M%S)"
    exit 1
  fi
  if [ ! -e "$R" ]; then mkdir -p ~/.local/share; unzip -q "$Z" -d ~/.local/share; fi
  if [ ! -f "$R/skills/brief-to-merge/VERSION" ]; then echo "Không phải file zip của b2m: $Z"; exit 1; fi
  if [ -L "$L" ]; then echo "Trước đó b2m trỏ vào đây (thư mục đó vẫn còn): $(readlink "$L")"; rm "$L"; fi
  mkdir -p ~/.claude/skills
  ln -s "$R/skills/brief-to-merge" "$L"
  echo "CÀI GÓI: ĐẠT $(cat "$L/VERSION")"
)
```
**Windows**
```powershell
& {
  $ErrorActionPreference = 'Stop'
  $Z = "$HOME\Downloads\b2m-0.2.4.zip"
  $R = "$HOME\.local\share\$((Get-Item $Z).BaseName)"
  $L = "$HOME\.claude\skills\brief-to-merge"
  $old = Get-Item $L -Force -ErrorAction SilentlyContinue
  if ($old -and $old.LinkType -ne 'Junction') {
    "Máy ĐÃ CÓ một thư mục b2m: không đổi gì. Cất nó bằng lệnh này, rồi dán lại khối:"
    "     Move-Item `"$L`" `"$HOME\b2m-old-$(Get-Date -Format 'yyyyMMdd-HHmmss')`""
    return
  }
  if (-not (Test-Path $R)) { Expand-Archive $Z "$HOME\.local\share" }
  if (-not (Test-Path "$R\skills\brief-to-merge\VERSION")) { throw "Không phải file zip của b2m: $Z" }
  if ($old) {
    "Trước đó b2m trỏ vào đây (thư mục đó vẫn còn): $(@($old.Target)[0])"
    cmd /c rmdir "$L"
  }
  New-Item -ItemType Directory -Force "$HOME\.claude\skills" | Out-Null
  New-Item -ItemType Junction -Path $L -Target "$R\skills\brief-to-merge" | Out-Null
  "CÀI GÓI: ĐẠT $(Get-Content "$L\VERSION")"
}
```
**Thấy khi đạt:** `CÀI GÓI: ĐẠT` kèm số phiên bản.

File zip được giải nén vào một thư mục riêng trong `.local/share`. Có bản mới thì lưu file zip mới rồi chạy lại khối với tên mới: liên kết chuyển sang bản mới,
thư mục cũ vẫn còn. `/b2m update` không cập nhật được bản cài từ zip và sẽ nói rõ như vậy.

## Bước 5: tạo dự án để thử
**Mac**
```bash
(
  set -e
  P=~/Code/my-project
  K=~/.claude/skills/brief-to-merge
  if [ -e "$P" ]; then echo "ĐÃ CÓ $P: không ghi đè, dừng"; exit 1; fi
  if [ ! -f "$K/VERSION" ]; then echo "Chưa cài gói: làm bước 4 trước"; exit 1; fi
  mkdir -p "$P/docs/product" "$P/docs/decisions"
  cd "$P"
  git init -q
  git symbolic-ref HEAD refs/heads/main
  cat > AGENTS.md <<'X'
# my-project
Tài liệu và câu trả lời viết bằng tiếng Việt, giải thích bằng lời thường. Chủ dự án đọc đặc tả trước khi viết code.
X
  echo '@AGENTS.md' > CLAUDE.md
  cat > .brief-to-merge.yml <<X
kit: { version: "$(cat "$K/VERSION")", sha256: "$(bun "$K/scripts/run.ts" kit-hash.py)" }
project: { name: my-project, default_branch: main, output_language: vi }
docs: { specs: docs/product, prd_srs: docs/product, decisions: docs/decisions }
test: { command: "bun test", ci_required: false, runs_on: code }
models: { vendors: [claude] }
machines:
  split_code_test: false
  list:
    - { id: laptop, role: both, slots: 1, agents: [claude] }
X
  bun "$K/scripts/run.ts" check-config.py --repo .
  git add AGENTS.md CLAUDE.md .brief-to-merge.yml
  git commit -q -m "Khởi tạo dự án"
  echo "DỰ ÁN: ĐẠT"
)
```
**Windows**
```powershell
& {
  $ErrorActionPreference = 'Stop'
  $P = "$HOME\Code\my-project"
  $K = "$HOME\.claude\skills\brief-to-merge"
  if (Test-Path $P) { "ĐÃ CÓ ${P}: không ghi đè, dừng"; return }
  if (-not (Test-Path "$K\VERSION")) { "Chưa cài gói: làm bước 4 trước"; return }
  function Save-Text($name, $text) { [IO.File]::WriteAllText("$P\$name", ($text -replace "`r", '') + "`n") }
  function Check($what) { if ($LASTEXITCODE) { throw "$what không chạy được: dừng" } }
  $sha = bun "$K\scripts\run.ts" kit-hash.py; Check 'kit-hash.py'
  New-Item -ItemType Directory -Force "$P\docs\product", "$P\docs\decisions" | Out-Null
  Save-Text 'AGENTS.md' @'
# my-project
Tài liệu và câu trả lời viết bằng tiếng Việt, giải thích bằng lời thường. Chủ dự án đọc đặc tả trước khi viết code.
'@
  Save-Text 'CLAUDE.md' '@AGENTS.md'
  Save-Text '.brief-to-merge.yml' @"
kit: { version: "$(Get-Content "$K\VERSION")", sha256: "$sha" }
project: { name: my-project, default_branch: main, output_language: vi }
docs: { specs: docs/product, prd_srs: docs/product, decisions: docs/decisions }
test: { command: "bun test", ci_required: false, runs_on: code }
models: { vendors: [claude] }
machines:
  split_code_test: false
  list:
    - { id: laptop, role: both, slots: 1, agents: [claude] }
"@
  Set-Location $P
  git init -q; Check 'git init'
  git symbolic-ref HEAD refs/heads/main; Check 'git symbolic-ref'
  bun "$K\scripts\run.ts" check-config.py --repo .; Check 'check-config.py'
  git add AGENTS.md CLAUDE.md .brief-to-merge.yml; Check 'git add'
  git commit -q -m "Khởi tạo dự án"; Check 'git commit'
  "DỰ ÁN: ĐẠT"
}
```
**Thấy khi đạt:** `OK .brief-to-merge.yml` và `DỰ ÁN: ĐẠT`. Trên Windows, dòng `LF will be replaced by CRLF` chỉ là ghi chú của git.

Kiểm tiếp tài khoản gọi được các model (chờ tối đa vài phút, có dùng một ít hạn mức Claude). Chạy trong thư mục dự án:
```
cd "$HOME/Code/my-project"
bun "$HOME/.claude/skills/brief-to-merge/scripts/run.ts" check-config.py --repo . --ping
```
**Thấy khi đạt:** mọi dòng `PING` kết thúc bằng `OK` (thường ba dòng, hai dòng nếu đã bỏ `fable`) và dòng cuối là `OK .brief-to-merge.yml`. Có dòng `ERROR models ping` thì xem bảng "Khi gặp lỗi".

## Bước 6: lần chạy đầu tiên
```
cd "$HOME/Code/my-project"
claude
```
Gõ `/b2m`. **Thấy khi đạt:** Claude hỏi chạy bước nào và dùng ngôn ngữ nào. Bấm Esc, rồi bắt đầu bằng một brief:
```
/b2m brief Tôi muốn một trang để nhóm lưu các đường link hữu ích kèm ghi chú ngắn và tìm lại bằng từ khoá. Hỏi tôi những điểm chưa rõ trong một lần, đề xuất bản đầu nhỏ nhất dùng được, và dùng Mode: full.
```
**Thấy khi đạt:** có `BRIEF.md` trong `docs/product/<tên>/` kèm câu hỏi, và Claude dừng chờ bạn trả lời. Đọc và sửa brief, rồi gõ
`/b2m spec <thư mục>`, sau đó là `/b2m code <thư mục>` và `/b2m verify <thư mục>`.

Muốn xem file của dự án, mở thêm một cửa sổ và dán `open "$HOME/Code/my-project"` trên Mac, hoặc `explorer "$HOME\Code\my-project"` trên Windows.

Máy chỉ có Claude thì không có người chấm khác hãng: hãy tự đọc đặc tả trước bước code.

## Phần chưa chạy được trên Windows
Các bước `brief`, `spec`, `code` và `verify` dùng được trên Windows, trừ phần **kiểm app thật** (`scripts/app-check/`, dùng Playwright) và phần ký báo cáo (`scripts/app-gate.py`). Chúng dừng với một câu báo rõ, và báo cáo nghiệm thu ghi là
chưa kiểm app thật; không bao giờ báo đạt giả. Cần phần này thì dùng Mac, Linux hoặc WSL (cuối trang).

## Trước bước code
- **GitHub, trước `/b2m code`:** luật chỉ coi một việc là xong khi nó đã nằm trên GitHub, nơi bạn xem và bấm gộp. Cài GitHub CLI
  (https://cli.github.com) và chạy `gh auth login`. Lần đầu **chính bạn** đưa `main` lên, vì AI không bao giờ được đẩy vào nhánh mặc định. Trong thư mục dự án:
  ```
  git switch main
  gh repo create my-project --private --source . --push
  ```
  Từ đó AI chỉ đẩy nhánh làm việc và mở pull request nháp. GitHub Free không bật được bảo vệ nhánh cho repo riêng tư: ở đó đây là luật AI tự
  tuân theo, không phải khoá. Không có GitHub thì Claude để code trên nhánh trong máy, in phần mô tả pull request
  và dừng ở đó.
- **Trình duyệt kiểm thử, trước `/b2m verify` đầu tiên có màn hình (Mac, Linux, WSL):** khi dự án đã có code, bảo Claude cài Playwright và Chromium cho dự án,
  theo `scripts/app-check/README.md` của gói. Chưa cài thì báo cáo ghi là chưa kiểm app thật.

## Dùng cho dự án có sẵn
Không chép gói vào dự án. Thêm `.brief-to-merge.yml` ở gốc dự án (bước 5 có mẫu tối thiểu, `references/config-schema.md` có đủ các
trường) rồi kiểm nó. `test.command` là lệnh chạy test của dự án. `kit.sha256` là mã nhận dạng của gói đang cài; lệnh đầu in ra mã đó.
```
bun "$HOME/.claude/skills/brief-to-merge/scripts/run.ts" kit-hash.py
bun "$HOME/.claude/skills/brief-to-merge/scripts/run.ts" check-config.py --repo .
```

## Cập nhật
Gõ `/b2m update` trong Claude Code, hoặc:
```
bun "$HOME/.claude/skills/brief-to-merge/scripts/run.ts" kit-release.py update
```
Lệnh đọc các tag phát hành của kho bạn đã cài, chuyển bản clone sang bản mới nhất, và từ chối nếu bạn đã sửa file trong bản clone.
Sau đó sửa `kit.version` và `kit.sha256` ở từng dự án. Mở phiên Claude Code mới. Bạn cài từ file zip thì làm lại mục "Cài từ file zip" với file mới.

Làm tay, hoặc quay về bản cũ: `git -C "$HOME/.local/share/b2m" fetch --tags`, rồi
`git -C "$HOME/.local/share/b2m" checkout --detach <tag>`.

## Gỡ
**Mac**
```bash
rm ~/.claude/skills/brief-to-merge
```
**Windows**
```powershell
cmd /c rmdir "$HOME\.claude\skills\brief-to-merge"
```
Lệnh này chỉ xoá liên kết, và thế là đủ. Nếu bạn đã thêm, gỡ cả liên kết Codex `.agents/skills/brief-to-merge` theo cách tương tự và dòng trạng thái
(`/statusline delete` trong Claude Code). Dự án của bạn không bị đụng tới.

Muốn lấy lại cả dung lượng đĩa thì trước hết chạy `git -C "$HOME/.local/share/b2m" status --short`. Lệnh không in gì nếu bạn chưa sửa file nào trong bản clone; có file nào
thì chép file đó ra chỗ khác. Sau đó xoá `.local/share/b2m` trong thư mục nhà, và `.cache/brief-to-merge` nếu có. Cài từ zip thì không có phép kiểm này:
chép những gì bạn đã thêm trong `.local/share/b2m-<phiên bản>` ra chỗ khác, rồi xoá thư mục đó.

## Khi gặp lỗi
| Thấy | Làm gì |
|---|---|
| `THIẾU bun` hoặc `THIẾU claude` | Đóng cửa sổ, mở lại, kiểm lại như bước 2. Trên Mac vẫn thiếu: dán `for f in ~/.zshrc ~/.bashrc; do echo 'export PATH="$HOME/.local/bin:$HOME/.bun/bin:$PATH"' >> "$f"; done`, đóng rồi mở lại |
| Trên Windows mở lại vẫn `THIẾU claude` | Claude Code nằm ở `.local\bin` trong thư mục nhà. Mở Settings → tìm "environment variables" → "Edit environment variables for your account" → `Path` → New → `%USERPROFILE%\.local\bin`, rồi mở cửa sổ mới |
| Trên Windows `THIẾU python`, hoặc Microsoft Store tự mở | Windows đang chạy lối tắt của Store chứ không phải Python. Chạy lại dòng Python ở bước 1, mở cửa sổ mới. Vẫn vậy: Settings → tìm "app execution aliases" → tắt `python.exe` và `python3.exe` |
| `Python 3.9 or newer was not found` | Như dòng trên; trên Mac thì làm bước 1 |
| `Could not resolve host` hoặc `not found` ở bước 4 | Kiểm mạng và địa chỉ kho, dán lại khối |
| `ĐÃ CÓ một bản b2m trên máy` | Chạy lệnh cất bản cũ mà khối in ra, dán lại khối |
| `Kho chưa có tag phát hành nào` | Kho chưa có bản phát hành; thử lại sau |
| `ĐÃ CÓ …my-project` | Đổi tên thư mục đó, hoặc đổi `my-project` trong khối |
| `Please tell me who you are` | Làm phần khai tên ở bước 3, đổi tên thư mục `my-project`, dán lại bước 5 |
| Không nhận `/b2m` | Gõ `/exit`, rồi mở lại `claude` trong thư mục dự án |
| Mở `claude` trên Windows báo `requires git-bash` hoặc không thấy git-bash | Thiếu Git: làm lại bước 1, mở cửa sổ mới |
| `ERROR models ping` nêu đủ `opus`, `sonnet` và `fable` | Chưa đăng nhập: làm lại bước 3 (bỏ qua các dòng `PING` của hãng khác, script thử chúng làm phương án thay thế) |
| `ERROR models ping` chỉ nêu `fable` | Tài khoản không có model này: dùng `models: { vendors: [claude], root_cause: opus, docs_council: [sonnet] }` |
| `Mode: small needs one docs_council reviewer from a different vendor` | Bảo Claude chuyển việc sang `Mode: full` và viết PRD, SRS, SPEC |

## Tuỳ chọn
**Dòng trạng thái** (model, nhánh, ngữ cảnh đã dùng, hạn mức, bản mới):
```
bun "$HOME/.claude/skills/brief-to-merge/scripts/run.ts" statusline.py install
```
**Thấy khi đạt:** `STATUS LINE: OK`. Lệnh không bao giờ thay dòng trạng thái khác. Gỡ bằng `/statusline delete` trong Claude Code.

**Codex.** Cho bạn người chấm khác hãng và đường tắt cho việc nhỏ. Cài Codex CLI ≥ 0.175.0, chạy `codex login`, rồi đặt liên kết tới gói.
Mac:
```bash
mkdir -p ~/.agents/skills && ln -s "$(readlink ~/.claude/skills/brief-to-merge)" ~/.agents/skills/brief-to-merge
```
Windows:
```powershell
New-Item -ItemType Directory -Force "$HOME\.agents\skills" | Out-Null
New-Item -ItemType Junction -Path "$HOME\.agents\skills\brief-to-merge" -Target @((Get-Item "$HOME\.claude\skills\brief-to-merge").Target)[0]
```
Trong `.brief-to-merge.yml` dùng `vendors: [claude, codex]` và `agents: [claude, codex]`, rồi chạy lại phép kiểm `--ping`.

**Antigravity CLI (model Gemini).** Chương trình là `agy`, giá trị trong yml là `gemini`, liên kết đặt ở `~/.gemini/config/skills/brief-to-merge`.
Xem `references/models.md`.

**Tên file tiếng Việt.** `scripts/name-guard.py pre-commit` trong hook pre-commit của dự án báo file và thư mục mới đặt tên tiếng Việt;
`pre-push` làm việc đó với nhánh. File `.name-guard.txt` có `mode: warn` hoặc `mode: off` để nới.

## WSL: chỉ khi cần kiểm app thật trên Windows
Bỏ qua mục này nếu bạn không cần kiểm app thật trên máy Windows. WSL là tính năng của Windows để chạy Ubuntu. Đây là một bản cài thứ hai, tách riêng: xong khối W4 thì
làm lại bước 2 đến bước 5 **trong cửa sổ Ubuntu, bằng các khối ghi Mac**. Cần Windows 11, hoặc Windows 10 bản 2004 trở lên. Đường này chưa được thử từ đầu đến cuối.

**W1. Xem máy đã có gì. Dán ở PowerShell.** Bấm phím Windows, gõ `PowerShell`, chọn **Run as administrator** (Chạy với quyền quản trị), bấm Yes:
```powershell
wsl -l -v
```
| Thấy | Làm tiếp |
|---|---|
| Có dòng `Ubuntu-22.04` hoặc `Ubuntu-24.04`, cột VERSION là `2` | Đã có Ubuntu: bỏ qua W2, sang W3 và mở đúng bản đó |
| Có dòng `Ubuntu` không ghi số | Dán `wsl -d Ubuntu -- cat /etc/os-release`, xem dòng `VERSION_ID`. Từ `22.04` trở lên: dùng được, làm như dòng trên (cột VERSION là `1` thì xem dòng dưới). Thấp hơn: làm như dòng `Ubuntu-20.04` |
| Có dòng đó nhưng VERSION là `1` | Dán `wsl --set-version Ubuntu-24.04 2` (thay `Ubuntu-24.04` bằng đúng tên trong cột NAME), chờ xong, sang W3 |
| Chỉ có `Ubuntu-20.04` hoặc `Ubuntu-18.04` | Bản này quá cũ: làm W2 để cài thêm Ubuntu-24.04, bản cũ vẫn giữ nguyên. Ở W3 mở đúng ứng dụng `Ubuntu 24.04` |
| Báo chưa có bản phân phối nào, chỉ có `docker-desktop`, hoặc báo WSL chưa cài (máy hỏi bấm phím để cài thì bấm Ctrl + C) | Làm W2 |

**W2. Cài Ubuntu. Dán ở PowerShell quyền quản trị:**
```powershell
wsl --install -d Ubuntu-24.04
```
Chờ xong rồi **khởi động lại máy** nếu được yêu cầu.
**Thấy khi đạt:** sau khi khởi động lại, `wsl -l -v` có dòng `Ubuntu-24.04` với VERSION là `2`.

**W3. Mở Ubuntu.** Bấm phím Windows, gõ `Ubuntu`, mở ứng dụng Ubuntu. Lần đầu máy hỏi tên (chữ thường, không dấu, không cách) và mật khẩu.
Khi gõ mật khẩu **không có chữ nào hiện ra**, đó là bình thường: cứ gõ rồi Enter, gõ lại lần nữa rồi Enter. Nhớ mật khẩu này.
**Thấy khi đạt:** dòng kết thúc bằng dấu `$`.

**W4. Cài công cụ nền. Dán ở cửa sổ Ubuntu** (bấm chuột phải để dán). Dán riêng khối này, nhập mật khẩu vừa đặt, chờ chạy xong hẳn:
```bash
sudo apt update && sudo apt install -y git python3 curl unzip
```
**Thấy khi đạt:** dấu `$` trở lại, không có dòng bắt đầu bằng `E:`. Từ đây trở đi **mọi khối đều dán ở cửa sổ Ubuntu**.

| Thấy | Làm gì |
|---|---|
| `wsl` is not recognized, hoặc `wsl` không nhận lệnh `--install` | Windows quá cũ: chạy Windows Update, khởi động lại, làm lại W1 |
| Lỗi `0x80370102`, hoặc nhắc bật virtualization / Virtual Machine Platform | Máy chưa bật ảo hoá. Mở Task Manager → Performance → CPU, xem dòng Virtualization. `Disabled` → bật Intel VT-x hoặc AMD SVM trong BIOS (nhờ bộ phận IT, máy công ty thường khoá mục này). `Enabled` → dán ở PowerShell quyền quản trị `wsl --install --no-distribution`, khởi động lại, làm lại W2 |
| `requires elevation` hoặc `Access is denied` ở PowerShell | Mở lại PowerShell bằng Run as administrator |
| Python dưới 3.9 trong Ubuntu | Bản Ubuntu quá cũ: làm W2 để cài thêm Ubuntu-24.04, mở ứng dụng `Ubuntu 24.04` rồi làm lại từ W4 |
| Gõ mật khẩu Ubuntu mà không thấy chữ | Bình thường, cứ gõ rồi Enter |
| Quên mật khẩu Ubuntu | Dán ở PowerShell `wsl -d Ubuntu-24.04 -u root passwd TÊN` (thay `Ubuntu-24.04` bằng tên trong cột NAME của `wsl -l -v`, `TÊN` bằng tên đã đặt trong Ubuntu) |
| `sudo`, `apt` hoặc `export` is not recognized | Dán nhầm vào PowerShell. Dòng lệnh bắt đầu bằng `PS C:\` là PowerShell; mở cửa sổ Ubuntu (kết thúc bằng `$`) rồi dán lại |
| `wsl: command not found` | Dán nhầm vào Ubuntu: khối có `wsl` dán ở PowerShell |
| Khối W4 báo `Temporary failure resolving` | Ubuntu chưa ra được mạng: tắt VPN, dán `wsl --shutdown` ở PowerShell, mở lại Ubuntu |
