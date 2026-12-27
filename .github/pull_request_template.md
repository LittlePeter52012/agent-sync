## Summary

- What does this change fix or add?
- Why is it needed?

## Verification

- [ ] Isolated unit tests pass (`HOME="$TMPH" AGENT_HUB_ROOT="$TMPH/hub" python3 -m unittest discover -s tests`)
- [ ] Shell and Python syntax checks pass (`bash -n`, `python3 -m py_compile`)
- [ ] Privacy audit passes (`bash scripts/privacy-audit.sh`)
- [ ] No private Hub content, credentials, or personal paths included
- [ ] Updated `CHANGELOG.md` and bilingual README (`README.md` / `README.zh-CN.md`) if user-facing behavior changed
