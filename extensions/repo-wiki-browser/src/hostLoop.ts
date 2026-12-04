import * as fs from 'fs';
import * as path from 'path';

export const EVAL_OUTPUT = '.repo-agent-eval';
export const DEFAULT_GENERATE_COMMAND =
    'uv run repo-wiki generate --profile qoder-like --output .repo-agent-eval';
export const DEFAULT_VERIFY_COMMAND =
    'repo-wiki verify --profile qoder-like --ci --output .repo-agent-eval';
export const DEFAULT_PUBLISH_COMMAND =
    'repo-wiki release-publish --output .repo-agent-eval';

export type ReadyGapKind =
    | 'ready'
    | 'not_generated'
    | 'not_verified'
    | 'verify_failed'
    | 'not_published'
    | 'release_not_ready'
    | 'empty_navigation';

export type ReadyGapAction = 'generate' | 'verify' | 'publish' | 'none';

export interface ReadyGapDiagnosis {
    kind: ReadyGapKind;
    nextAction: ReadyGapAction;
    nextCommand: string;
    runId?: string;
    failureReason?: string;
}

function pickString(value: unknown): string | undefined {
    return typeof value === 'string' && value.trim() !== '' ? value.trim() : undefined;
}

export function pickReleaseReadyString(manifest: Record<string, unknown>): string | undefined {
    const direct =
        pickString(manifest.release_status) ??
        pickString(manifest.readiness_state) ??
        pickString(manifest.readiness);
    if (direct) {
        return direct;
    }
    const nested = manifest.readiness;
    if (nested && typeof nested === 'object' && !Array.isArray(nested)) {
        const r = nested as Record<string, unknown>;
        return pickString(r.readiness_state) ?? pickString(r.status);
    }
    return undefined;
}

// Diagnostics may inspect a run manifest and its strict report, never candidate content.
function readObject(root: string, ...parts: string[]): Record<string, unknown> | undefined {
    try {
        const file = path.join(root, ...parts);
        if (fs.realpathSync(file) !== file || !fs.statSync(file).isFile()) {
            return undefined;
        }
        const value: unknown = JSON.parse(fs.readFileSync(file, 'utf8'));
        return value && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : undefined;
    } catch {
        return undefined;
    }
}

function latestCandidate(evalRoot: string): {runId: string; directory: string} | undefined {
    let latest: {runId: string; directory: string} | undefined;
    for (const bucket of [path.join(evalRoot, 'runs'), evalRoot]) {
        try {
            if (fs.realpathSync(bucket) !== bucket) { continue; }
            for (const entry of fs.readdirSync(bucket, {withFileTypes: true})) {
                if (!entry.isDirectory() || entry.name.startsWith('.') ||
                    (bucket === evalRoot && ['runs', 'repowiki'].includes(entry.name))) { continue; }
                const directory = path.join(bucket, entry.name);
                const manifest = readObject(directory, 'manifest.json');
                if (!manifest) { continue; }
                const runId = pickString(manifest.run_id) ?? entry.name;
                if (!latest || runId > latest.runId) { latest = {runId, directory}; }
            }
        } catch { /* Missing or inaccessible candidate directory. */ }
    }
    return latest;
}

function asStringList(value: unknown): string[] {
    if (!Array.isArray(value)) {
        return [];
    }
    return value.map((item) => pickString(item)).filter((item): item is string => Boolean(item));
}

function isVerifyFailed(report: Record<string, unknown> | undefined): boolean {
    if (!report) {
        return false;
    }
    const grade = (pickString(report.grade) ?? '').toUpperCase();
    const status = (pickString(report.status) ?? '').toUpperCase();
    const summary = report.summary && typeof report.summary === 'object' && !Array.isArray(report.summary)
        ? report.summary as Record<string, unknown>
        : undefined;
    const gate = report.gate_summary && typeof report.gate_summary === 'object' && !Array.isArray(report.gate_summary)
        ? report.gate_summary as Record<string, unknown>
        : undefined;
    const hardFailures = typeof summary?.hard_gate_failures === 'number' ? summary.hard_gate_failures : 0;
    const codes = asStringList(report.hard_gate_codes);
    return (typeof report.exit_code === 'number' && report.exit_code !== 0) || grade === 'FAIL'
        || status === 'NOT_READY'
        || hardFailures > 0
        || gate?.hard_gate_blocking === true
        || codes.length > 0;
}

function isVerifyPassed(report: Record<string, unknown> | undefined): boolean {
    if (!report) {
        return false;
    }
    const grade = (pickString(report.grade) ?? '').toUpperCase();
    return grade === 'PASS' && !isVerifyFailed(report);
}

function verifyFailureReason(report: Record<string, unknown> | undefined): string | undefined {
    if (!report) {
        return undefined;
    }
    const codes = asStringList(report.hard_gate_codes);
    if (codes.length > 0) {
        return codes.join(', ');
    }
    return pickString(report.error)
        ?? pickString(report.message)
        ?? pickString(report.grade)
        ?? pickString(report.status);
}

export function diagnoseReadyGap(workspaceRoot: string, browsable: boolean): ReadyGapDiagnosis {
    const evalRoot = path.join(fs.realpathSync(workspaceRoot), EVAL_OUTPUT);
    const latest = latestCandidate(evalRoot);
    const runId = latest?.runId;
    if (browsable) {
        return { kind: 'ready', nextAction: 'none', nextCommand: '', runId };
    }
    const root = path.join(evalRoot, 'repowiki', 'zh');
    const manifest = readObject(root, 'manifest.json');
    if (manifest || fs.existsSync(path.join(root, 'manifest.json'))) {
        const state = manifest && pickReleaseReadyString(manifest);
        if (state?.toUpperCase() === 'READY') {
            return { kind: 'empty_navigation', nextAction: 'generate', nextCommand: DEFAULT_GENERATE_COMMAND, runId };
        }
        return { kind: 'release_not_ready', nextAction: 'verify', nextCommand: DEFAULT_VERIFY_COMMAND, failureReason: state ?? 'unknown', runId };
    }
    if (latest) {
        const report = readObject(latest.directory, 'reports', 'strict-verify-output.json');
        if (isVerifyPassed(report)) {
            return { kind: 'not_published', nextAction: 'publish', nextCommand: DEFAULT_PUBLISH_COMMAND, runId };
        }
        return { kind: isVerifyFailed(report) ? 'verify_failed' : 'not_verified', nextAction: 'verify',
            nextCommand: DEFAULT_VERIFY_COMMAND, runId, failureReason: verifyFailureReason(report) };
    }
    return { kind: 'not_generated', nextAction: 'generate', nextCommand: DEFAULT_GENERATE_COMMAND };
}

export function readyGapCopy(diagnosis: ReadyGapDiagnosis, locale: string): { title: string; detail: string } {
    const en = locale === 'en';
    switch (diagnosis.kind) {
        case 'ready':
            return {
                title: en ? 'READY Wiki available' : '已发布 READY Wiki',
                detail: en ? 'Sidebar is reading the published release.' : '侧栏正在读取已发布的 READY release。',
            };
        case 'not_generated':
            return {
                title: en ? 'Wiki has not been generated' : '尚未生成 Wiki',
                detail: en
                    ? 'No qoder-like run exists under .repo-agent-eval. Generate first.'
                    : '`.repo-agent-eval` 下还没有 qoder-like run。请先生成。',
            };
        case 'not_verified':
            return {
                title: en ? 'Generated, not verified' : '已生成但尚未验证',
                detail: en
                    ? `Run ${diagnosis.runId ?? '(latest)'} exists, but strict verify has not passed.`
                    : `已有 run ${diagnosis.runId ?? '（最新）'}，但尚未通过严格验证。`,
            };
        case 'verify_failed':
            return {
                title: en ? 'Verification failed' : '验证未通过',
                detail: en
                    ? `Run ${diagnosis.runId ?? '(latest)'} failed HARD/SOFT gates: ${diagnosis.failureReason ?? 'see verify output'}.`
                    : `run ${diagnosis.runId ?? '（最新）'} 未通过门禁：${diagnosis.failureReason ?? '见验证输出'}。`,
            };
        case 'not_published':
            return {
                title: en ? 'Verified, not published' : '已验证但尚未发布 READY',
                detail: en
                    ? `Run ${diagnosis.runId ?? '(latest)'} passed verify. Publish it to .repo-agent-eval/repowiki/zh.`
                    : `run ${diagnosis.runId ?? '（最新）'} 已验证通过。发布后侧栏才能浏览 READY Wiki。`,
            };
        case 'release_not_ready':
            return {
                title: en ? 'Release exists but is not READY' : '发布目录存在但不是 READY',
                detail: en
                    ? `Found a release manifest with status ${diagnosis.failureReason ?? 'unknown'}.`
                    : `找到 release manifest，状态为 ${diagnosis.failureReason ?? 'unknown'}。`,
            };
        case 'empty_navigation':
            return {
                title: en ? 'READY release has no browsable pages' : 'READY 导航为空或页面不可读',
                detail: en
                    ? 'Regenerate the navigation and page files, then verify and publish.'
                    : '请重新生成导航和页面，再验证并发布。',
            };
    }
}
