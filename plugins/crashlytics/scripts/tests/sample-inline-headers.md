### Crash: IllegalArgumentException when a photo is shared from the gallery

**Basic info**:
- Exception: `IllegalArgumentException: Failed to find configured root`
- Affected users: unknown (REST fallback, no counters)
- App version: 3.0.0 (300)
- Android API: 34
- Component: UI / photo sharing

**Stack trace analysis**:
- `ShareUriFactory.kt:21` — `FileProvider.getUriForFile(context, authority, file)`: the file is outside every configured path.
- `GalleryScreen.kt:58` — `shareUriFactory.create(photo.file)`.
- `GalleryViewModel.kt:44` — `onShareClicked(photo)` emits the share event.

**Checked files**:
- `feature/gallery/src/main/java/com/example/gallery/ShareUriFactory.kt`: lines 15-25 (Jane Doe, `c3c3c3c3c3`)
- `feature/gallery/src/main/res/xml/file_paths.xml`: lines 1-6 (John Smith, `d4d4d4d4d4`)

**Executed commands**:
- `git blame -L 15,25 origin/main -- feature/gallery/src/main/java/com/example/gallery/ShareUriFactory.kt`
- `git log origin/main --oneline -8 -- feature/gallery/src/main/res/xml/file_paths.xml`

**Root cause**:
`ShareUriFactory` asks `FileProvider` for a URI of a photo stored in the external cache directory. `file_paths.xml` declares only the internal cache, so the provider finds no matching root and throws before the share sheet opens.

**Proposed fix**:

**Before:**
```xml
<cache-path name="photos" path="photos/" />
```

**After:**
```xml
<cache-path name="photos" path="photos/" />
<external-cache-path name="external_photos" path="photos/" />
```

**Assignee**: Jane Doe
- Source: `git blame -L 15,25 origin/main -- feature/gallery/.../ShareUriFactory.kt` — line 21 → Jane Doe, `c3c3c3c3c3`.
- Alternative: John Smith — blame `file_paths.xml:3`.

**Context & Prevention**:
- **Trigger**: the user opens a photo in the gallery and taps Share.
- **Why now**: large photos moved to the external cache in 3.0.0 and the provider paths were not updated.
- **Prevention**: add an instrumented test that shares a file from every storage directory the gallery uses.

## JIRA Brief

**Crash**: IllegalArgumentException when sharing a photo from the gallery
**Component**: gallery / sharing
**Assignee**: Jane Doe (git blame: feature/gallery/src/main/java/com/example/gallery/ShareUriFactory.kt:21)

**Problem**: The app crashes instead of opening the share sheet.

**Stack trace**:
```
IllegalArgumentException: Failed to find configured root
  at ShareUriFactory.create (ShareUriFactory.kt:21)
  at GalleryScreen.share (GalleryScreen.kt:58)
  at GalleryViewModel.onShareClicked (GalleryViewModel.kt:44)
```

**Cause**: `file_paths.xml:3` does not declare the external cache directory.

**Fix**:
```xml
<external-cache-path name="external_photos" path="photos/" />
```

**Reproduction**:
1. Open the gallery and pick a photo larger than 5 MB.
2. Tap Share.
3. The app crashes.

**Firebase**: https://console.firebase.google.com/project/example-project/crashlytics/app/android:com.example.app/issues/0123456789abcdef0123456789abcdef
