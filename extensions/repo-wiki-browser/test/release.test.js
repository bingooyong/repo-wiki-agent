const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const test = require('node:test');
const Module = require('node:module');

test('sidebar follows the CLI lifecycle and opens only the published long-form and cards', async (t) => {
    const work = fs.mkdtempSync(path.join(os.tmpdir(), 'wiki-sidebar-'));
    t.after(() => fs.rmSync(work, {recursive: true, force: true}));
    const root = fs.realpathSync(work);
    const output = path.join(root, '.repo-agent-eval');
    const run = path.join(output, 'runs/a');
    const release = path.join(output, 'repowiki/zh');
    const write = (target, value) => {
        fs.mkdirSync(path.dirname(target), {recursive: true});
        fs.writeFileSync(target, typeof value === 'string' ? value : JSON.stringify(value));
    };
    const commands = new Map(), opened = [], warnings = [], sent = [];
    let sidebar;
    const view = {webview: {onDidReceiveMessage() {}}};
    const vscode = {
        workspace: {isTrusted: true, workspaceFolders: [{uri: {fsPath: root}}],
            onDidChangeConfiguration() {}, getConfiguration: () => ({get() {}})},
        window: {registerWebviewViewProvider: (_, provider) => {sidebar = provider;},
            onDidChangeActiveTextEditor() {}, showWarningMessage: msg => warnings.push(msg),
            showQuickPick: items => items[0], createTerminal: () => ({show() {}, sendText(cmd) {sent.push(cmd);}})},
        commands: {registerCommand: (key, fn) => commands.set(key, fn), executeCommand: (...args) => opened.push(args)},
        Uri: {file: fsPath => ({fsPath})}
    };
    const load = Module._load;
    Module._load = function (id, ...args) {return id === 'vscode' ? vscode : load.call(this, id, ...args);};
    let ext;
    try { ext = require('../out/extension'); } finally { Module._load = load; }
    const api = ext.activate({subscriptions: [], secrets: {get: async () => undefined}});
    sidebar.resolveWebviewView(view);
    async function check(text, action) {
        await sidebar.refresh();
        assert.ok(view.webview.html.includes(text), text);
        if (action) assert.ok(view.webview.html.includes('class="primary" data-command="' + action + '"'), action);
    }
    await check('尚未生成 Wiki', 'update');
    write(path.join(run, 'manifest.json'), {run_id: 'a'});
    await check('已生成但尚未验证', 'verify');
    write(path.join(run, 'reports/strict-verify-output.json'), {grade: 'FAIL', hard_gate_codes: ['TEST_GATE']});
    await check('TEST_GATE', 'verify');
    write(path.join(run, 'reports/strict-verify-output.json'), {grade: 'PASS'});
    await check('已验证但尚未发布 READY', 'publish');
    const manifestFile = path.join(release, 'manifest.json');
    write(manifestFile, {release_status: 'REVIEW_ONLY'});
    await check('发布目录存在但不是 READY', 'verify');
    write(manifestFile, '{broken');
    await check('发布目录存在但不是 READY', 'verify');
    const manifest = {release_status: 'READY', navigation_tree: [], source_run_id: 'published',
        target_git_commit: '0123456789ab', generated_at: '2026-02-01', stats: {llm: {model: 'published-model'}},
        metadata: {knowledge_index: '../knowledge/zh/_index.yaml'}};
    write(manifestFile, manifest);
    await check('READY 导航为空或页面不可读', 'update');
    manifest.navigation_tree = [{type: 'page', label: 'Wiki page', path: 'one.md'}];
    manifest.page_registry = [{path: 'one.md', generation_mode: 'rule', verify_status: 'WARN', citation_coverage: 0.75}];
    write(manifestFile, manifest);
    write(path.join(release, 'content/one.md'), '# Wiki page');
    write(path.join(release, 'meta/page-registry.json'), {pages: [{path: 'one.md', citation_count: 2}]});
    write(path.join(release, 'meta/evidence-index.json'), {spans: [{page_relative_path: 'one.md', source_path: 'app.py', start_line: 2, end_line: 3}]});
    const card = path.join(output, 'repowiki/knowledge/zh/Team/概述.md');
    write(path.join(output, 'repowiki/knowledge/zh/_index.yaml'), 'modules: {}');
    write(card, 'Card');
    await check('浏览知识卡');
    for (const value of ['生成模式 rule', '验证 WARN', '引用覆盖 75%', '2 条引用', 'app.py L2-3', 'published-model', '2026-02-01']) {
        assert.ok(view.webview.html.includes(value), value);
    }
    await commands.get('repoWikiBrowser.openKnowledgeCards')();
    assert.equal(opened.at(-1)[1].fsPath, card);
    commands.get('repoWikiBrowser.openPage')('one.md');
    assert.equal(opened.at(-1)[1].fsPath, path.join(release, 'content/one.md'));
    write(path.join(root, 'app.py'), 'one\ntwo\nthree\n');
    const md = api.extendMarkdownIt({renderer: {render: () => '<h1>Wiki page</h1>'}});
    const preview = {currentDocument: {scheme: 'file', fsPath: path.join(release, 'content/one.md')}};
    assert.equal(md.renderer.render([], {}, {}), '<h1>Wiki page</h1>');
    assert.ok(md.renderer.render([], {}, preview).includes('data-href="../../../../app.py#L2"'));
    fs.unlinkSync(path.join(root, 'app.py'));
    assert.ok(md.renderer.render([], {}, preview).includes('引用失效'));
    delete manifest.metadata;
    delete manifest.page_registry;
    write(manifestFile, manifest);
    await check('生成模式 未知');
    assert.ok(!view.webview.html.includes('浏览知识卡'));
    for (const target of ['runVerify','releasePublish']) commands.get('repoWikiBrowser.' + target)();
    assert.deepEqual(sent, ['repo-wiki verify --profile qoder-like --ci --output .repo-agent-eval', 'repo-wiki release-publish --output .repo-agent-eval']);
    fs.unlinkSync(manifestFile);
    commands.get('repoWikiBrowser.openPage')('one.md');
    assert.ok(warnings.at(-1).includes('Rejected'));
});
