"""Mutation run over gchub.mac's guards (v9.5 review; opt-in, about 4 minutes):

    python tests/agent/macro_mutants.py [repo root]

Each mutant turns one guard off; the behavioural tests (the real macro run
by fakes/macro_interp) and the static test should each kill it, or say why
not (M1-M3 and M21/M22 are only static: a second guard already refuses the
same lines). The macro is restored after each mutant."""
import subprocess, sys, pathlib
R = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else pathlib.Path(__file__).resolve().parents[2]
MAC = R / "agent/gc_agent/chemstation/macro/gchub.mac"
PY = sys.executable
ORIG = MAC.read_bytes()
N = "\r\n"
MUTS = [
 ("M1 ';' check off", 'If Instr(ln$, Chr$(59)) > 0 Then', 'If Instr(ln$, Chr$(59)) > 999 Then'),
 ("M2 ':' check off", 'If Instr(ln$, Chr$(58)) > 0 Then', 'If Instr(ln$, Chr$(58)) > 999 Then'),
 ("M3 '!' check off", 'If Instr(ln$, Chr$(33)) > 0 Then', 'If Instr(ln$, Chr$(33)) > 999 Then'),
 ("M4 outside-quote chars unchecked", 'If Instr(os$, c$) = 0 Then', 'If Instr(os$, c$) = -1 Then'),
 ("M5 inside-quote chars unchecked", 'If Instr(iq$, c$) = 0 Then', 'If Instr(iq$, c$) = -1 Then'),
 ("M6 unbalanced quote allowed", 'If (q = 1) Or (nb = 0) Then', 'If (nb = 0) Then'),
 ("M7 any C verb allowed", 'Return "not a command the GC Hub macro runs"', 'Return ""'),
 ("M8 any Q expr allowed", 'Return "not a value the GC Hub macro reads"', 'Return ""'),
 ("M9 pass-2 recheck off", '        wy$ = GCHubLineWhy$(ln$)' + N + '        If GCHubE <> 0 Then' + N + '          wy$ = "the line check stopped on an error (" + _ErrMsg$ + ")"' + N + '        EndIf' + N + '        If wy$ <> "" Then' + N + '          Print #93', '        wy$ = ""' + N + '        If GCHubE <> 0 Then' + N + '          wy$ = "the line check stopped on an error (" + _ErrMsg$ + ")"' + N + '        EndIf' + N + '        If wy$ <> "" Then' + N + '          Print #93'),
 ("M10 length cap off", 'If Len(ln$) > 207 Then', 'If Len(ln$) > 9999 Then'),
 ("M11 layout check off", 'If (ln$[5:5] <> " ") Or (ln$[7:7] <> " ") Then', 'If 1 = 2 Then'),
 ("M12 tag check off", 'If GCHubOnly(ln$[1:4], "0123456789") <> 1 Then' + N + '    Return "a line has no tag"', 'If 1 = 2 Then' + N + '    Return "a line has no tag"'),
 ("M13 prefix compare off", 'If bd$[1:nb] <> pf$ Then', 'If 1 = 2 Then'),
 ("M14 pass-1 verdict ignored", 'If GCHubOk <> 1 Then', 'If 1 = 2 Then'),
 ("M15 nonce check off", 'If GCHubOnly(hd$[20:35], "0123456789abcdef") <> 1 Then', 'If 1 = 2 Then'),
 ("M16 END check off", 'If (GCHubE <> 0) Or (ln$ <> ("END " + GCHubNonce$)) Then', 'If 1 = 2 Then'),
 ("M17 pass-1 line check off", '      wy$ = GCHubLineWhy$(ln$)' + N + '      If GCHubE <> 0 Then', '      wy$ = ""' + N + '      If GCHubE <> 0 Then'),
 ("M21 pass-1 preset refusal off", '      wy$ = "the line check did not finish"', '      wy$ = ""'),
 ("M22 pass-2 error check off", '        If GCHubE <> 0 Then' + N + '          wy$ = "the line check stopped on an error (" + _ErrMsg$ + ")"', '        If 1 = 2 Then' + N + '          wy$ = "the line check stopped on an error (" + _ErrMsg$ + ")"'),
 ("M23 start sweep off", '  GCHubSweep "txt", "gone"' + N, ''),
 ("X6 the loop's own offline check off", '  If GCHubOff <> 0 Then' + N + '    GCHubFatal$ = "this is an offline ChemStation session"', '  If 1 = 2 Then' + N + '    GCHubFatal$ = "this is an offline ChemStation session"'),
 ("X11 a stale file not set aside runs on", '      If FileStat(MODE, cf$) <> -1 Then' + N + '        GCHubFatal$ = "a stale', '      If 1 = 2 Then' + N + '        GCHubFatal$ = "a stale'),
 ("X12 data-file folder check off", 'If (Instr(bd$, "/") > 0) Or (Instr(bd$, Chr$(92)) > 0) Or (Instr(bd$, "..") > 0) Then', 'If 1 = 2 Then'),
 ("X13 CP withdrawal off", '  If GCHubCpGo <> 1 Then' + N + '    Return', '  If 1 = 2 Then' + N + '    Return'),
 ("M18 line-count cap off", 'If Val(hd$[44:47]) > 500 Then', 'If Val(hd$[44:47]) > 9999 Then'),
 ("M19 Q kind routed to C check", '    Return GCHubQWhy$(bd$)', '    Return GCHubCWhy$(bd$)'),
 ("M20 C outside set widened (letters)", 'os$ = "0123456789 ,-."', 'os$ = "0123456789 ,-.ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_$+()"'),
 # v9.5.1: a file of reads only is checked once, as each line runs
 ("M24 quick look takes any kind as a read", 'If ln$[6:6] <> "Q" Then', 'If 1 = 2 Then'),
 ("M25 a line no read in a reads-only file runs", 'If (GCHubQOnce = 1) And (kd$ <> "Q") Then', 'If 1 = 2 Then'),
 ("M26 a refused read doesn't stop its file", '            ! v9.5.2: a file of reads only stops at its first refused line' + N + '            ix = GCHubCount', '            ! v9.5.2: a file of reads only stops at its first refused line'),
 ("M27 the whole check skipped after the quick look", '  If (GCHubQOnce <> 1) And (GCHubFatal$ = "") Then', '  If 1 = 2 Then'),
]
BEH = ["tests/agent/test_cs_macro_review.py", "tests/agent/test_cs_macro_loop.py", "tests/agent/test_cs_macrolink.py",
       "tests/agent/test_cs_macro_phase0.py", "tests/agent/test_cs_macroprobe.py",
       "tests/agent/test_cs_macro_render.py", "tests/agent/test_cs_v951_reads.py"]
STA = ["tests/agent/test_cs_macro_static.py"]
def run(files):
    r = subprocess.run([PY, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", *files],
                       cwd=R, capture_output=True, text=True)
    last = [l for l in r.stdout.splitlines() if l.strip()][-1:] or ["?"]
    fails = [l for l in r.stdout.splitlines() if l.startswith("FAILED")]
    return r.returncode, last[0], fails[:2]
try:
    only = [a for a in sys.argv[2:]]
    for name, old, new in MUTS:
        if only and name.split()[0] not in only:
            continue
        src = ORIG.decode("ascii")
        if old not in src:
            print(f"{name}: PATTERN NOT FOUND"); continue
        MAC.write_bytes(src.replace(old, new, 1).encode("ascii"))
        b = run(BEH); s = run(STA)
        print(f"{name}\n   behavioural: {'KILLED' if b[0] else 'SURVIVED'} {b[2]}\n   static:      {'KILLED' if s[0] else 'SURVIVED'} {s[2]}")
finally:
    MAC.write_bytes(ORIG)
    print("restored:", MAC.read_bytes() == ORIG)
