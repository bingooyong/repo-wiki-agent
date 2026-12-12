// Run with the editor's --extensionTestsPath and an isolated fixture workspace.
const vscode = require('vscode');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

exports.run = async function () {
    const root = vscode.workspace.workspaceFolders[0].uri.fsPath;
    // Refuse to write fixtures to a user's workspace.
    assert.equal(fs.readFileSync(path.join(root, '.repo-wiki-host-fixture'), 'utf8'), 'isolated');
    const record = msg => fs.appendFileSync(path.join(root, 'host-result.txt'), msg + '\n');
    record('START ' + vscode.env.appName + ' ' + vscode.version);
    try {
        const write = (file, value) => {
            fs.mkdirSync(path.dirname(file), {recursive: true});
            fs.writeFileSync(file, typeof value === 'string' ? value : JSON.stringify(value));
        };
        const wiki = path.join(root, '.repo-agent-eval/repowiki');
        write(path.join(wiki, 'zh/manifest.json'), {release_status: 'READY', metadata: {knowledge_index: '../knowledge/zh/_index.yaml'},
            navigation_tree: [{type: 'page', label: 'Project', path: 'project.md'}]});
        write(path.join(wiki, 'zh/content/project.md'), '# Project');
        write(path.join(wiki, 'zh/meta/evidence-index.json'), {spans: [
            {page_relative_path: 'project.md', source_path: 'sample.py', start_line: 2, end_line: 3},
            {page_relative_path: 'project.md', source_path: 'missing.py', start_line: 1}
        ]});
        write(path.join(wiki, 'knowledge/zh/_index.yaml'), 'schema_version: 1');
        write(path.join(wiki, 'knowledge/zh/Project/概述.md'), '# Card');
        write(path.join(root, 'sample.py'), 'one\ntwo\nthree\nfour\n');
        const extension = vscode.extensions.getExtension('repo-agent.repo-wiki-browser');
        assert.ok(extension);
        await extension.activate();
        const execute = (...args) => vscode.commands.executeCommand(...args);
        record('activated');
        await execute('repoWikiBrowser.sidebar.focus');
        record('sidebar focused');
        await execute('repoWikiBrowser.refreshTree');
        await execute('repoWikiBrowser.openViewer');
        async function waitFor(check) {
            for (let i = 0; i < 80; i++) {
                if (check()) return;
                await new Promise(resolve => setTimeout(resolve, 100));
            }
            assert.ok(check(), 'expected editor state');
        }
        const preview = name => vscode.window.tabGroups.all.some(group => group.tabs.some(tab =>
            tab.label.includes(name) && tab.input instanceof vscode.TabInputWebview));
        await waitFor(() => preview('project') || preview('Project'));
        const doc = await vscode.workspace.openTextDocument(vscode.Uri.file(path.join(wiki, 'zh/content/project.md')));
        const html = await execute('markdown.api.render', doc);
        assert.ok(html.includes('data-href="../../../../sample.py#L2"'), 'missing preview source link');
        assert.ok(html.includes('missing.py L1（引用失效）'), 'missing invalid citation warning');
        record('PASS published Markdown preview with source link and invalid citation warning');
        await execute('repoWikiBrowser.openSourceCitation', {source_path: 'sample.py', start_line: 2, end_line: 3});
        await waitFor(() => vscode.window.activeTextEditor?.document.fileName === path.join(root, 'sample.py'));
        const selection = vscode.window.activeTextEditor.selection;
        assert.deepEqual([selection.start.line, selection.end.line], [1,2]);
        record('PASS source citation selected lines 2–3');
        const pick = execute('repoWikiBrowser.openKnowledgeCards');
        await new Promise(resolve => setTimeout(resolve, 800));
        await execute('workbench.action.acceptSelectedQuickOpenItem');
        await pick;
        await waitFor(() => preview('概述'));
        record('PASS published knowledge card preview');
        record('HOST_RESULT ' + vscode.env.appName + ' ' + vscode.version);
    } catch (error) { record(String(error.stack || error)); throw error; }
};
