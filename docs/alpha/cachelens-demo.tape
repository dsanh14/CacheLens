Output cachelens-alpha-demo.mp4
Output cachelens-alpha-demo.gif

Set Shell zsh
Set FontSize 15
Set Width 1400
Set Height 820
Set Padding 20
Set Theme "Catppuccin Mocha"
Set TypingSpeed 40ms
Set PlaybackSpeed 1.0

Hide
Type "setopt interactive_comments; clear" Enter
Show

Type "# CacheLens alpha demo: Observe, Diagnose, Recommend, Estimate on a synthetic log" Enter
Sleep 2s

Type "uv run cachelens synth -o data/demo/trace.jsonl -n 400 -t 8 --seed 7" Sleep 500ms Enter
Wait
Sleep 2s

Type "uv run cachelens analyze data/demo/trace.jsonl -o data/demo/result.json --plan data/demo/plan.txt --price openai/gpt-5-mini" Sleep 500ms Enter
# Wait for the prompt to return, so a slow analyze is never cleared before it is read
Wait
Sleep 8s

Type "setopt interactive_comments; clear" Enter
Type "# The plan: what to move, and the simulated cached-token share before and after" Enter
Sleep 1s
Type "head -24 data/demo/plan.txt" Sleep 500ms Enter
Wait
Sleep 14s
