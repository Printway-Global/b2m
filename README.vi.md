# brief-to-merge (b2m)

[English](README.md)

Một skill buộc AI viết code đi theo các bước cố định, giữa các bước có kiểm tra: ghi chú ngắn thành brief, brief thành đặc tả, đặc tả phải qua
cổng rồi mới được viết code, và code về theo từng pull request nhỏ do một model khác chấm. Bạn là người quyết định và bấm Merge.

Đây là quy trình làm phần mềm (luật, mẫu và script kiểm tra), không phải phần mềm có sẵn để dùng ngay.

**Dành cho:** người làm phần mềm bằng Claude Code, một mình hoặc nhóm nhỏ, muốn chốt các câu hỏi còn mở trước khi AI viết code.
**Không hợp với:** sửa nhanh một dòng, hoặc việc mà bạn không muốn đọc đặc tả.

## Làm được gì

| Lệnh | Kết quả |
|---|---|
| `/b2m brief <ghi chú>` | `BRIEF.md` kèm những câu hỏi chỉ bạn trả lời được |
| `/b2m spec <thư mục>` | đặc tả đã chấm qua cổng, rồi bảng chia việc. `Mode: full` viết PRD, SRS và SPEC; `Mode: small` chỉ một SPEC ngắn |
| `/b2m code <thư mục>` | pull request nháp, được test và chấm; AI không tự gộp. Mặc định mỗi cái không quá 800 dòng code; với `pr.mode: slices` thì mỗi tính năng một pull request, chấm từng lát |
| `/b2m verify <thư mục>` | báo cáo so code với đặc tả |
| `/b2m update` | chuyển bản cài bằng git sang bản phát hành mới nhất |

Menu `/` của Claude Code liệt kê đúng các lệnh này với dấu hai chấm, ví dụ `/b2m:brief`.

## Chưa làm được

- Chưa tự giao việc cho nhiều máy, chưa điều phối máy test, chưa tự gộp pull request. Luật đã viết sẵn; phần chạy bạn tự lo.
- Đường tắt cho việc nhỏ (`Mode: small`) cần model của hai hãng. Chỉ có Claude thì mọi việc đi đường đầy đủ.
- Trên Windows, phần kiểm app thật (Playwright) và phần ký báo cáo chưa chạy được. Chúng báo rõ và không bao giờ báo đạt giả. Phần còn lại chạy thẳng, không cần WSL.
- Đã thử trên macOS và một máy Windows 11. Trên Windows đã thử cài đặt và một dự án mẫu nhỏ đi trọn `brief`, `spec`, `code`, `verify`, chỉ với
  Claude và không có GitHub, nên phần mở pull request ở đó chưa được thử. Linux và WSL chưa được thử từ đầu đến cuối.
- Chưa có số đo công bố nào về mức cải thiện kết quả.

## Cài đặt

Làm theo [install.vi.md](skills/brief-to-merge/install.vi.md) ([English](skills/brief-to-merge/install.md)): dán vài khối lệnh trên Mac hoặc trong
PowerShell trên Windows, cài từ kho hoặc từ file zip. Cần Claude Code, git, Python 3.9 trở lên và `bun`. Từ bước `code` cần thêm tài khoản GitHub và lệnh `gh`. Codex và
Antigravity CLI là tuỳ chọn. Code luôn được chấm bằng model khác model đã viết, mặc định cùng hãng. Codex thêm người chấm khác hãng cho đặc tả; khi đi cùng hãng khác, Antigravity chỉ chấm đặc tả.

## Ví dụ đầu tiên

Trong dự án đã tạo theo `install.vi.md`, mở Claude Code và gõ:

```
/b2m brief Tôi muốn một trang để nhóm lưu các đường link hữu ích kèm ghi chú ngắn và tìm lại bằng từ khoá. Hỏi tôi những điểm chưa rõ trong một lần, đề xuất bản đầu nhỏ nhất dùng được, và dùng Mode: full.
```

Trả lời câu hỏi, đọc `BRIEF.md`, rồi tiếp tục bằng `/b2m spec <thư mục vừa tạo>`.

## Đóng góp và bảo mật

Xem [CONTRIBUTING.md](CONTRIBUTING.md) và [SECURITY.md](SECURITY.md) (tiếng Anh). Các thay đổi ghi ở
[CHANGELOG.md](skills/brief-to-merge/CHANGELOG.md).

## Giấy phép

Apache License 2.0, xem [LICENSE](LICENSE) và [NOTICE](NOTICE). Bản quyền 2026 Printway Global Inc.

Dự án không liên kết với Anthropic, OpenAI hay Google, không được các hãng này bảo trợ hay chứng thực. Claude, Codex, Gemini và các tên
sản phẩm khác thuộc về chủ của chúng, chỉ được nhắc để nói gói làm việc với công cụ nào.
