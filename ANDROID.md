# WorkHub on phones

**Android app (Trusted Web Activity).** It shows your live HTTPS site full screen, with phone alerts, from the Play Store.
1. Put WorkHub on your HTTPS domain (see README: `WORKHUB_HTTPS=1`).
2. On your own computer (Node 18+, Java 17+): `./android/build.sh work.yourdomain.com [in.yourname.workhub]`. It makes `app-release-bundle.aab` (upload to Play Console) and an `.apk` to test.
3. Run `npx @bubblewrap/cli fingerprint list`, put the SHA-256 in `WORKHUB_ANDROID_SHA256` (and the package in `WORKHUB_ANDROID_PACKAGE`) on the server. `/.well-known/assetlinks.json` then proves the app and site belong together and hides the browser bar.
I could not build the app file here (it needs Java, the Android SDK and the internet), so this step is yours.

**iPhone.** Open the site in Safari, Share, Add to Home Screen. Phone alerts work on iOS 16.4 and newer for the Home Screen app. A Play-Store-style iOS app needs a Mac and an Apple developer account.

**Updates.** Deploy new files and restart. Every open site, Home Screen app and Android app sees "A new version is ready. Update" within about 10 minutes, or when the person comes back to the app. One tap loads it. The Android app shows your live site, so a normal deploy needs no Play Store upload. Upload a new app only if you change the package name, icon, app name or signing key.

**Live location on phones.** Sharing works while the WorkHub page is open (a browser cannot track in the background). Real background tracking needs a native app with a "location while in use" service; that is a later project.
