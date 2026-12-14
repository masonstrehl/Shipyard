# Language Pack: Apple / Swift / SwiftUI

Optional add-on to `CLEANUP-RULES.md` for macOS / iOS Swift projects.

1. **System colors & Dynamic Type:** Use semantic color assets and system text styles so Light Mode, Dark Mode, and Accessibility text sizes work automatically.
2. **No state as a trigger:** Do not set a `@State` boolean just to react in `.onChange` / `.task(id:)` and reset it; call the action directly. Do not sync derived state in `.onAppear` / `.onChange`.
3. **Lazy heavy state:** `@State var model = HeavyModel()` re-runs `HeavyModel()` on every parent init—own it at a stable root or initialize lazily.
4. **Framework undo & navigation:** Use native `UndoManager`, `NavigationStack`, `List(.insetGrouped)` / `Form`, `Toggle`, and `LabeledContent` before building custom wrappers.
5. **Typed persistence:** Stored rows (SwiftData / CoreData / SQLite) hold typed keys/enums, never localized UI strings.
6. **Accurate target manifests:** Entitlements, `Info.plist` usage descriptions, background modes, and `PrivacyInfo.xcprivacy` must match what that exact target ships.
