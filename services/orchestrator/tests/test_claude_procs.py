from tanayos_orchestrator.claude_procs import ClaudeProc, external_sessions


def test_external_sessions_match_folder_and_skip_ours(tmp_path):
    proj = tmp_path / "Pantheon"
    (proj / "app").mkdir(parents=True)
    other = tmp_path / "PantheonOther"
    other.mkdir()
    procs = [
        ClaudeProc(1, str(proj), "Tue Oct 6"),          # user's session in the folder
        ClaudeProc(2, str(proj / "app"), "x"),          # in a subfolder
        ClaudeProc(3, str(other), "x"),                 # a different folder with a similar name
        ClaudeProc(4, str(proj), "x"),                  # TanayOS's own agent
    ]
    found = external_sessions(proj, {4}, procs=procs)
    assert [p.pid for p in found] == [1, 2]
