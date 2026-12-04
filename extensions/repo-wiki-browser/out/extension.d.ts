import * as vscode from 'vscode';
export declare function activate(context: vscode.ExtensionContext): {
    extendMarkdownIt: typeof extendMarkdownIt;
};
export declare function deactivate(): void;
export declare function safeResolveReleasePagePath(contentDir: string, candidatePath: string, workspaceRoot?: string, releaseRoot?: string, manifestPath?: string): {
    absolutePath: string;
    relativePath: string;
} | undefined;
interface SourceCitation {
    sourcePath: string;
    startLine?: number;
    endLine?: number;
}
export declare function parseSourceCitation(citation: unknown): SourceCitation | undefined;
interface MarkdownEngine {
    renderer: {
        render(tokens: unknown[], options: unknown, env?: {
            currentDocument?: vscode.Uri;
        }): string;
    };
}
declare function extendMarkdownIt(md: MarkdownEngine): MarkdownEngine;
export {};
//# sourceMappingURL=extension.d.ts.map