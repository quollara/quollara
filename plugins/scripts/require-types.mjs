// Stops the type check with what to do when Claude Code's declarations of
// the mod API are missing. Claude Code writes them into the plugin's
// .claude-plugin/types/ when an interactive session loads the plugin; they
// are Claude Code's, so the repository never holds them.
import {existsSync} from 'node:fs';

if (
  !existsSync(
    new URL('../quollara/.claude-plugin/types/tsconfig.json', import.meta.url),
  )
) {
  console.error(
    [
      "Claude Code's types for the plugin are missing.",
      'Start Claude Code once with the plugin, then quit it:',
      '  claude --plugin-dir plugins/quollara',
    ].join('\n'),
  );
  process.exit(1);
}
