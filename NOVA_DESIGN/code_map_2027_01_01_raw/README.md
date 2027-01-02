# Raw section reports for CODE_MAP_2027_01_01

These are the unedited reports of the 27 readers who each read one contiguous section of
`nova_compiler.nova` (C01-C13), `nova_runtime.c` (R01-R11) or b-int's own diff (B1-B3) on
2027-01-01, against master 9bcab9aa. `READER_BRIEF.md` is the instruction every reader got.

**Unverified.** Only the findings repeated in `../CODE_MAP_2027_01_01.md` sections 1 and 5 were
re-checked against the code (and, where marked, reproduced). Everything else here is a lead, not a
fact; a few claims were checked and dropped (see section 6 of the code map).

`repro/` holds the small NOVA programs used to reproduce the compiler and runtime bugs. Expected
correct outputs: t1 "ok: other arm"; t3 205; t4 "b"; t6 defers 0,1,2,3 before "end"; t7/t7b the
caller's list unchanged; c1, c3 rejected by the checker; c2 prints [1, 2, 3]; m1 10.5, "c", and a
type error for join; m2 1; r2 ["\nhello"]; r4 [] or an error; slice [1, 2].
