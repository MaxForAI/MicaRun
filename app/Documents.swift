import AppKit
import PDFKit
import UniformTypeIdentifiers

/// Only text from a user-selected, local file crosses the bridge.
enum LocalDocument {
    struct Issue: Error {
        let message: String
        init(_ text: String) { message = text }
    }

    static func extract(_ url:URL) throws -> [Message] {
        guard url.isFileURL, let attrs = try? url.resourceValues(forKeys: [.fileSizeKey,.isRegularFileKey,.isSymbolicLinkKey]),
              attrs.isRegularFile == true, attrs.isSymbolicLink != true, let size = attrs.fileSize,
              size <= 32*1024*1024 else { throw Issue(L("请选取不超过 32 MB 的本机文件。")) }
        let ext = url.pathExtension.lowercased()
        var pages: [Message] = []
        var total = 0
        func append(_ content:String, page:Int) throws {
            let text = content.replacingOccurrences(of:"\r\n",with:"\n")
                .replacingOccurrences(of:"\r",with:"\n").trimmingCharacters(in:.whitespacesAndNewlines)
            if text.isEmpty { return }
            total += text.utf8.count
            guard total <= 1024*1024 else { throw Issue(L("正文超过 1 MB，请分成几个文件后再导入。")) }
            pages.append(["text":text,"page":page])
        }
        if ext == "pdf" {
            guard let pdf = PDFDocument(url:url), !pdf.isLocked, pdf.allowsCopying,
                  pdf.pageCount <= 512 else { throw Issue(L("请选择允许复制文字、未加密且不超过 512 页的 PDF。")) }
            for n in 0..<pdf.pageCount {
                try autoreleasepool {
                    try append(pdf.page(at:n)?.string ?? "", page:n+1)
                }
            }
        } else if ["txt","md","markdown"].contains(ext), size <= 1024*1024,
                  let content = try? String(contentsOf:url,encoding:.utf8), !content.contains("\0") {
            try append(content, page:0)
        } else { throw Issue(L("请选择 UTF-8 编码的 TXT、Markdown 或带文字的 PDF。")) }
        guard !pages.isEmpty else { throw Issue(L("没有可读取的文字。扫描件请先做文字识别。")) }
        return pages
    }

    @MainActor static func choose(in window:NSWindow, deliver:@escaping (Message)->Void, send:@escaping (Message)->Void) {
        let picker = NSOpenPanel()
        picker.allowedContentTypes = [.pdf, .plainText, UTType(filenameExtension:"md") ?? .text,
                                       UTType(filenameExtension:"markdown") ?? .text]
        picker.allowsMultipleSelection = false
        picker.canChooseDirectories = false
        picker.message = L("选择 PDF、Markdown 或纯文本。只读取正文，不执行文档内的操作。")
        picker.beginSheetModal(for:window) { result in
            guard result == .OK, let file = picker.url else { return }
            DispatchQueue.global(qos:.userInitiated).async {
                do {
                    let pages = try extract(file)
                    DispatchQueue.main.async {
                        send(["op":"notes","action":"document","title":file.lastPathComponent,"pages":pages])
                    }
                } catch {
                    DispatchQueue.main.async {
                        deliver(["event":"error","message":(error as? Issue)?.message ?? L("资料无效或过大，请检查源文件。")])
                    }
                }
            }
        }
    }
}
