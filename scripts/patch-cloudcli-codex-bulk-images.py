#!/usr/bin/env python3
"""Keep large CloudCLI Codex image batches out of a single API request.

Applies to the installed CloudCLI 1.37.9 dist-server bundle. Re-run after an
upgrade only after reviewing the upstream code; exact-match guards fail closed.
"""

import argparse
import os
from pathlib import Path
import shutil
import tempfile


RUNTIME = Path("dist-server/server/modules/providers/list/codex/codex-runtime.provider.js")
HISTORY = Path("dist-server/server/modules/providers/list/codex/codex-sessions.provider.js")
MARKER = "CLOUDCLI-PATCH:codex-bulk-image-references-20261119"


def replace_once(text: str, old: str, new: str, path: Path) -> str:
    count = text.count(old)
    if count != 1:
        raise RuntimeError(f"{path}: expected one matching block, found {count}")
    return text.replace(old, new, 1)


def patch_runtime(text: str, path: Path) -> str:
    text = replace_once(
        text,
        "import { existsSync } from 'node:fs';",
        "import { existsSync, realpathSync, statSync } from 'node:fs';",
        path,
    )
    text = replace_once(
        text,
        "import { appendFilesInputTag, buildCodexInputItems, normalizeImageDescriptors } from '../../../../shared/image-attachments.js';",
        "import { appendFilesInputTag, appendImagesInputTag, buildCodexInputItems, isAllowedImageSourcePath, normalizeImageDescriptors, resolveImageAbsolutePath } from '../../../../shared/image-attachments.js';",
        path,
    )
    old = """        const promptWithFiles = appendFilesInputTag(command, files);
        const turnInput = normalizeImageDescriptors(images).length > 0
            ? buildCodexInputItems(promptWithFiles, images, workingDirectory)
            : promptWithFiles;
"""
    new = """        const promptWithFiles = appendFilesInputTag(command, files);
        const turnInput = buildCodexTurnInput(promptWithFiles, images, workingDirectory);
"""
    text = replace_once(text, old, new, path)
    anchor = "export async function queryCodex(command, options = {}, ws, context) {"
    helper = f"""// {MARKER}
// Native image input is embedded in Codex history. Bulk screenshots can exceed
// the gateway's request-body limit, especially during automatic compaction.
// Give Codex validated local paths for larger batches so it reads them as needed.
export function buildCodexTurnInput(prompt, images, cwd) {{
    const descriptors = normalizeImageDescriptors(images).filter((descriptor) => {{
        try {{
            const imagePath = resolveImageAbsolutePath(cwd, descriptor.path);
            return isAllowedImageSourcePath(imagePath, cwd)
                && isAllowedImageSourcePath(realpathSync(imagePath), cwd);
        }} catch {{
            return false;
        }}
    }});
    if (descriptors.length === 0) return prompt;
    const bytes = descriptors.reduce((total, descriptor) => {{
        try {{ return total + statSync(resolveImageAbsolutePath(cwd, descriptor.path)).size; }}
        catch {{ return total; }}
    }}, 0);
    if (descriptors.length >= 5 || bytes >= 3 * 1024 * 1024) {{
        return appendImagesInputTag(prompt, descriptors);
    }}
    return buildCodexInputItems(prompt, descriptors, cwd);
}}

"""
    return replace_once(text, anchor, helper + anchor, path)


def patch_history(text: str, path: Path) -> str:
    text = replace_once(
        text,
        "import { parseFilesInputTag, toImageAttachments } from '../../../../shared/image-attachments.js';",
        "import { parseFilesInputTag, parseImagesInputTag, toImageAttachments } from '../../../../shared/image-attachments.js';",
        path,
    )
    old = """            const parsedFiles = parseFilesInputTag(content);
            const rawImages = Array.isArray(raw.images) && raw.images.length > 0 ? raw.images : undefined;
            const files = parsedFiles.attachments.length > 0 ? parsedFiles.attachments : undefined;
            if (!parsedFiles.text.trim() && !rawImages && !files) {
                return [];
            }
            return [createNormalizedMessage({
                    id: baseId,
                    sessionId,
                    timestamp: ts,
                    provider: PROVIDER,
                    kind: 'text',
                    role: 'user',
                    content: parsedFiles.text,
                    images: rawImages,
                    files,
"""
    new = """            // CLOUDCLI-PATCH:codex-bulk-image-references-20261119
            const parsedFiles = parseFilesInputTag(content);
            const parsedImages = parseImagesInputTag(parsedFiles.text);
            const rawImages = Array.isArray(raw.images) && raw.images.length > 0 ? raw.images : undefined;
            const images = rawImages || (parsedImages.attachments.length > 0 ? parsedImages.attachments : undefined);
            const files = parsedFiles.attachments.length > 0 ? parsedFiles.attachments : undefined;
            if (!parsedImages.text.trim() && !images && !files) {
                return [];
            }
            return [createNormalizedMessage({
                    id: baseId,
                    sessionId,
                    timestamp: ts,
                    provider: PROVIDER,
                    kind: 'text',
                    role: 'user',
                    content: parsedImages.text,
                    images,
                    files,
"""
    return replace_once(text, old, new, path)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path("/usr/local/node/lib/node_modules/@cloudcli-ai/cloudcli"))
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    changes = []
    for relative, patcher in ((RUNTIME, patch_runtime), (HISTORY, patch_history)):
        path = args.root / relative
        original = path.read_text()
        if MARKER in original:
            print(f"already patched: {path}")
            continue
        changes.append((path, original, patcher(original, path)))
    if args.check:
        print(f"patchable files: {len(changes)}")
        return
    for path, original, updated in changes:
        backup = path.with_name(path.name + ".backup-bulk-images-20261119")
        if not backup.exists():
            shutil.copy2(path, backup)
        with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, prefix=".cloudcli-patch-", delete=False) as out:
            out.write(updated)
            temp_name = out.name
        os.chmod(temp_name, path.stat().st_mode & 0o777)
        os.replace(temp_name, path)
        print(f"patched: {path} (backup: {backup})")


if __name__ == "__main__":
    main()
