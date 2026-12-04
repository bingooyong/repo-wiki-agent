// Run with the editor's --extensionTestsPath and an isolated fixture workspace.
const vscode = require('vscode');
const fs = require('node:fs');
const path = require('node:path');

exports.run = async function () {
    const root = vscode.workspace.workspaceFolders[0].uri.fsPath;
    // Refuse to write fixtures to a user's workspace.
    if (fs.readFileSync(path.join(root, '.repo-wiki-host-fixture'), 'utf8') !== 'isolated') {
        throw new Error('Cursor host fixture must be isolated.');
    }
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
    write(path.join(wiki, 'knowledge/zh/_index.yaml'), 'schema_version: 1');
    write(path.join(wiki, 'knowledge/zh/Project/概述.md'), '# Card');
    write(path.join(root, 'sample.py'), 'one\ntwo\nthree\nfour\n');
    const extension = vscode.extensions.getExtension('repo-agent.repo-wiki-browser');
    if (!extension) {
        throw new Error('Repo Wiki Browser development extension was not registered.');
    }
    await extension.activate();
    const execute = (...args) => vscode.commands.executeCommand(...args);
    record('activated');
    void execute('repoWikiBrowser.refreshTree');
    void execute('repoWikiBrowser.openViewer');
    void execute('repoWikiBrowser.openSourceCitation', {source_path: 'sample.py', start_line: 2, end_line: 3});
    void execute('repoWikiBrowser.openKnowledgeCards');
    record('PASS sidebar, preview, source citation, and knowledge-card commands dispatched');
    record('HOST_RESULT ' + vscode.env.appName + ' ' + vscode.version);
    } catch (error) { record(String(error.stack || error)); throw error; }
};
