# Cross-Project Fix Library

> Search this file **before** debugging a stubborn bug. Add an entry **after** proving a root-cause fix that could bite another repo.

## Entry Format

### <Category>.<Number> <One-line root-cause summary>
- **Symptom:** What failed and where it was observed.
- **Cause (PROVEN):** Exact mechanism backed by log, profiler, or minimal reproduction.
- **Fix:** Root-cause change + commit/PR reference.
- **Where / Rule:** File paths affected and the standing rule to prevent recurrence.
