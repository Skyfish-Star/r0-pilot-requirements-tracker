# User acceptance test script

WI-0001 Requirements Tracker. A person runs these steps in a browser and fills in Tester, Date and every Result (`pass` or `fail`). An agent never fills in a Result.

Tester: Ralf  Date: November 28, 2026

## Setup

Read this before step 1.

**Where the app runs.** The coordinator runs the application for you in a private test environment and gives you one start page: an HTTPS address. Open that address in your browser. It is private to your account. Nothing is installed on your computer, and the test environment and all its data are deleted after the test. Everything you create here is test data.

**How the test environment is made (for the coordinator).** It is a private GitHub Codespace of the app repository: `.devcontainer/devcontainer.json` and `.github/scripts/uat_stack.sh` build and start the stack and print the first Admin's one-time password once (VD-01).

**What you need.**
- A desktop browser. Chrome, Firefox and Edge (current versions) are used for the keyboard cases. Safari is used for the last case only if you have a Mac.
- An authenticator app on your phone (any app that makes 6-digit codes). Only the Admin account needs it.
- A small picture file on your computer, such as a screenshot, in PNG, JPEG, WebP or GIF format and under 10 MB. Any harmless picture will do; it will be uploaded to a test item.
- A second browser window in private or incognito mode (or a second browser), so that you can be logged in as two people at the same time.

**Accounts.** You create every account yourself through the app. Nothing exists beforehand except the first Admin.

| Account (example) | Role | Where it comes from |
| --- | --- | --- |
| `admin.sample` | Admin | Created by the coordinator with the operator command. The coordinator gives you its login name and a one-time temporary password, shown once. Steps 1 to 8. |
| `ada.sample` (display name "Ada Sample") | Reporter | Created by you in the app as Admin. Steps 11 to 13, first login in steps 19 to 21. |
| `tessa.sample` (display name "Tessa Sample") | Triager | Created by you in the app as Admin. Steps 15 to 17; first login at the start of TC-215. |
| `zed.sample` (display name "Zed Sample") | Reporter | A throw-away account created by you as Admin, only to be disabled and anonymised. Steps 22 to 27. |

The login names above are examples. You may choose others, but use the same names consistently. The case TC-216 (Admin) comes first because it creates the accounts that TC-215 (Reporter and Triager) and the keyboard cases need. If you run the cases in another order, create the accounts first.

**Passwords.** The app asks you to choose your own password at the first login. Use any phrase of 12 to 128 characters that you do not use anywhere else, for example `Sample phrase number one 2026` (made-up). The app checks that the password is not on a list of leaked passwords; if it is refused, choose another phrase. Do not use a real password of yours. Write the passwords you choose on paper for the duration of the test.

**Two things to avoid.** On the Change password screen, entering a wrong current password 5 times in a row locks that account for 15 minutes (this is as built, decision CD-05). Do not do it on purpose. If an account is locked, wait 15 minutes or use "Unlock" on the Users screen as Admin.

**Recording results.** Write `pass` or `fail` in the Result column for each step, and put anything odd in your own words in Notes. A step passes only if you saw everything in Expected.

## TC-216: Admin journey (create an account, reset a password, log in, change the password, anonymise, enrol an Admin)

| Step | TC | Action | Expected | Result | Notes |
| --- | --- | --- | --- | --- | --- |
| 1 | TC-216 | Open the start page address the coordinator gave you. Type the Admin login name and the one-time temporary password the coordinator gave you. Press "Log in". | The page "Log in" accepted you, and you are taken to the page "Set a new password" with the message "You must set a new password before you continue." The top of the page offers only "Log out" and no other menu. | pass| The browser shows a lock sign (HTTPS). Re-check 2026-11-28 after D-17 fix: a first visit shows the login page without the session-expired message.  |
| 2 | TC-216 | Try to open the item list by clicking the product name "Requirements Tracker" at the top. | You are sent back to "Set a new password". No other page can be reached until the password is changed. | pass| |
| 3 | TC-216 | In "Current password" type the temporary password. In "New password" type your chosen phrase. In "Repeat new password" type a different phrase. Press "Change password". | The message "The two new passwords do not match." appears and the password is not changed. | pass| |
| 4 | TC-216 | Type the temporary password again as the current password. Type a short new password of 5 characters in both new fields, for example `abc12`. Press "Change password". | The message "The new password must be 12 to 128 characters long." appears. | pass| |
| 5 | TC-216 | Type the temporary password as the current password, and your chosen phrase in both new password fields. Press "Change password". | You are taken to the page for setting up the authenticator with the message "Admin accounts must set up an authenticator app before you continue." (and "Your password has been changed."). Only "Log out" is offered at the top. | pass|  |
| 6 | TC-216 | Press "Start enrolment". In your phone's authenticator app, add an account by scanning the QR code on the screen (or type the secret shown beside it). In "Code from the app" type a wrong code, for example `000000`, and press "Confirm". | The message "The code is not correct. Check your authenticator app and try again." appears and the same secret stays on the screen. | pass| |
| 7 | TC-216 | Type the current 6-digit code from your phone into "Code from the app" and press "Confirm". | The page "Recovery codes" shows 10 codes with the message "Save these recovery codes now. They are shown only once and each works once." Copy them to paper or a safe place. | pass| The codes are not shown again after you leave this page. |
| 8 | TC-216 | Press "I have saved these codes, continue". | The item list opens. The top menu now shows "Items", "Capture item", "Users", "Audit log" and "Status". This Admin account is now enrolled. | pass| Re-run 2026-11-28 after D-15 fix: pass.  Menu spacing is now correct. |
| 9 | TC-216 | Open your name at the top right and press "Log out". Log in again with the Admin login name and your chosen password. | You are logged out with the message "You have been logged out." After the password, the page "Enter your code" opens. | pass| |
| 10 | TC-216 | Type a wrong code, `000000`, in "Code" and press "Continue". Then type the current code from your phone and press "Continue". | The wrong code gives "The code was not accepted. Try again." The right code opens the item list. | pass| |
| 11 | TC-216 | Choose "Users", then "New user". Type Login name `ada.sample`, Display name `Ada Sample`, and choose the role Reporter. Press "Create account". | The page "Temporary password" shows a 16-character temporary password for Ada Sample, the message "This temporary password is shown only once. Copy it now and do not reload this page. It stops working 24 hours after it was created." and "Valid for 24 hours." Copy the password to paper. | pass| Retest with the  D-23 fix. Resulted in "Your session has expired. Log in again. Changes you had not saved were not stored." directly after the log in with the code. Getting back to the Log in page. Loging in again with the code worked.  |
| 12 | TC-216 | Press the browser's reload button on the temporary password page (confirm the resend if the browser asks). | The message "This form was already submitted or has expired. Check the user list before trying again." appears and no password is shown. | pass| Re-run 2026-11-28 after D-14 fix: pass. The page is titled 'Conflict' with the expected message, no password shown.|
| 13 | TC-216 | Go back to the user list by choosing "Users". Look at the list. | The list shows one row for Ada Sample with role Reporter and state Enabled, and only one such row. | pass| |
| 14 | TC-216 | Choose "New user" and try to create the same login name again: Login name `ada.sample`, Display name `Ada Two`, role Reporter. Press "Create account". | The message "Login name already in use." appears and the form keeps what you typed. | pass| The same applies if you type ADA.SAMPLE in capitals. Re-run 2026-11-28 (Edge, 11bc8f9): pass |
| 15 | TC-216 | Create the Triager: Login name `tessa.sample`, Display name `Tessa Sample`, role Triager. Press "Create account". Copy the temporary password. | The page "Temporary password" shows a password for Tessa Sample. | pass| Re-run 2026-11-28 (Edge, 11bc8f9): pass|
| 16 | TC-216 | In the user list, in Tessa Sample's row, press "Reset password". | A page "Confirm: Reset password" names Tessa Sample and her login name and says a new temporary password will be shown once. | pass|  |
| 17 | TC-216 | Press "Confirm Reset password". Copy the new temporary password. | The page "Temporary password" shows a new password. It is different from the one in step 15. | pass|  |
| 18 | TC-216 | In your own row (admin.sample), look at the actions. | There is no "Reset password" and no "Reset MFA" button. The cell reads "Use Change password" and "Not available for your own account". | pass| |
| 19 | TC-216 | Open the private or incognito window. Open the start page. Log in as `ada.sample` with the temporary password from step 11. | The page "Set a new password" opens with "You must set a new password before you continue." | pass|  |
| 20 | TC-216 | Set a new password for Ada: current = the temporary password, new and repeat = a chosen phrase. Press "Change password". | The item list opens. There is no request to set up an authenticator (Reporters may skip it). The top menu shows only "Items" and "Capture item" (no "Users", "Audit log" or "Status"). | pass| |
| 21 | TC-216 | As Ada, open the account menu, choose "Change password". Type the current password, a new phrase, and the same phrase again. Press "Change password". | The item list opens with "Your password has been changed." | pass|  |
| 22 | TC-216 | Back in the Admin window, create a throw-away account: Login name `zed.sample`, Display name `Zed Sample`, role Reporter. Press "Create account". | The page "Temporary password" shows a password. | pass| Re-run 2026-11-28 (Edge, 11bc8f9): pass|
| 23 | TC-216 | In the user list, in Zed Sample's row, look for "Anonymise". | There is no "Anonymise" button on an enabled account. The row offers "Disable". | pass| |
| 24 | TC-216 | Press "Disable" in Zed Sample's row. On the confirmation page press "Confirm Disable account". | You return to the user list with "The account has been updated." Zed Sample's state reads "Disabled". | pass| |
| 25 | TC-216 | Press "Anonymise" in Zed Sample's row. On the confirmation page, do not tick the box, and press "Confirm Anonymise". | The message "Tick "I confirm" to anonymise this account." appears and nothing changes. | pass| |
| 26 | TC-216 | Tick "I confirm" and press "Confirm Anonymise" again. | You return to the user list with "The account has been updated." The row shows a placeholder name instead of "Zed Sample" and the state "Disabled, anonymised". | pass|  |
| 27 | TC-216 | Try to log in as `zed.sample` in the private window (log out as Ada first) with the temporary password from step 22. | "Login failed. Check your login name and password and try again." The same text is shown for any reason a login fails. | pass| |
| 28 | TC-216 | Record your overall verdict for the Admin journey in Notes: could you do it without help? | The journey (create an account, reset a password, log in as that account, change the password, anonymise a disabled account, enrol an Admin) was completed without help, or the problems are noted. | pass| completed without  help. |

## TC-215: Reporter and Triager journey (capture with a screenshot, rank, move from New to Completed)

Use Ada Sample (Reporter) in the private window, and Tessa Sample (Triager) in the normal window after you log the Admin out. Log Tessa in with the reset password from step 17; she is asked to set her own password first (same screen as step 19; use a chosen phrase).

| Step | TC | Action | Expected | Result | Notes |
| --- | --- | --- | --- | --- | --- |
| 29 | TC-215 | Log in as Ada in the private window, with her newest password. Choose "Capture item". Look at the form without typing. | The form "Capture item" shows Title, Description, Type (Requirement and Bug, neither chosen), Priority ("Choose a priority" shown) and the bug detail fields. There is no field for status, rank, reporter or date. | pass| |
| 30 | TC-215 | Press "Capture item" with the form empty. | An error summary appears at the top, and each missing field has its own message, for example "Title is required." | pass| Re-run 2026-11-28 after D-16 fix: pass. Error message now shows all empty required fields and the fields themsevles are marked red wiht an X. |
| 31 | TC-215 | Type Title `Sample: report export is slow`, Description `Made-up example for the acceptance test.`, choose Type Bug, Priority High. Under Bug details type `Open the report` in "Steps to reproduce". Press "Capture item". | The item page opens with the message "Item captured." It shows status New, priority High, Reporter Ada Sample, "No assignee" and "No attachments". | pass|  |
| 32 | TC-215 | In the Attachments panel, press "Choose file" under "Image file", pick your picture, and press "Upload". | The panel says "Uploading, please wait" while it runs, then lists the attachment with a small picture and the message "Attachment uploaded." (or "Attachment uploaded to the item"). The heading reads "Attachments (1 of 5)". | pass|  |
| 33 | TC-215 | Try to upload a text file or a document instead of a picture. | The message "File type not allowed. Allowed types: PNG, JPEG, WebP, GIF." appears and the existing attachment stays. | pass|  |
| 34 | TC-215 | Select "Download" next to the attachment. | The picture downloads or opens. | pass| |
| 35 | TC-215 | Capture a second item as Ada: Title `Sample: add a dark theme`, Description `Made-up example, second item.`, Type Requirement, Priority High. Press "Capture item". | The item page opens with "Item captured." and status New. | pass|  |
| 36 | TC-215 | As Ada, open the item list by choosing "Items". Look at the High rows. | Both items are listed under High, with rank 1 and rank 2 (the first is rank 1). There is no "Move" column for Ada. | pass|  |
| 37 | TC-215 | Log in as Tessa in the normal window (log the Admin out first), with the reset password from step 17. On the page "Set a new password", type that password in "Current password", and a made-up phrase of your own choice (12 to 128 characters) in "New password" and "Repeat new password". Press "Change password". Then choose "Items". | The page "Set a new password" opens with "You must set a new password before you continue." After "Change password" the message "Your password has been changed." appears. The list then shows both items. A "Move" column with a drag handle and "Up" and "Down" buttons is shown. | pass| I was forced to change Tessa's password. Retest with  D-23 fix successful |
| 38 | TC-215 | On the second item's row ("Sample: add a dark theme", rank 2) press "Up". | The item moves to rank 1 and "Sample: report export is slow" becomes rank 2. A reload of the page shows the same order. | pass| |
| 39 | TC-215 | Drag the second row's drag handle with the mouse above the first row and drop it. | The order swaps and a reload shows the same order. | pass|  |
| 40 | TC-215 | Open "Sample: report export is slow" by its title. In "Status" press "Move to In progress". | The status becomes In progress. The page shows "Status changed to In progress." (or "Status changed."). | pass| The button under Status is labeled "Move to In Progress", which is better. Re-run 2026-11-28 (Edge, 11bc8f9): pass|
| 41 | TC-215 | In "Status" press "Move to Ready for testing". | The status becomes Ready for testing. | pass| Re-run 2026-11-28 (Edge, 11bc8f9): pass|
| 42 | TC-215 | In "Status" press "Move to Completed". | The status becomes Completed. The only status button now offered is "Move to New". | pass| Re-run 2026-11-28 (Edge, 11bc8f9): pass|
| 43 | TC-215 | In the Ada window, open the same item. | The item shows status Completed and the message "You can view this item but not change it." There is no Edit link, no status buttons and no "Remove" button for Ada. | pass| |
| 44 | TC-215 | In the Tessa window, in "Status" press "Move to New". | The status returns to New, and the priority High and the rank are kept. | pass| The button is labeled "Move to New", which is better.|
| 45 | TC-215 | Record your overall verdict in Notes: could you capture, rank and move the item from New to Completed without help? | The journey was completed without help, or the problems are noted. | pass| completed without  help |

Note on behaviour as built: if you move the same item twice from two windows with an old page, the second move gets "Someone else changed this item. Reload to see the latest version. Your changes were not saved." rather than "That status change is not allowed." (CD-07). This is only seen when two people act at once and is not a step here.

## TC-206: Keyboard-only use (Chrome, Firefox and Edge)

Use only the keyboard: Tab, Shift+Tab, Enter, Space, Escape and the arrow keys. Do not touch the mouse. Log in as Tessa (Triager) because she can move rows. Make sure there are at least two items of the same priority in the list and none is Completed for the upload step (use the items from TC-215, and capture one more with the keyboard in step 51). Run steps 46 to 59 completely in Chrome, then completely in Firefox, then completely in Edge. Write the result of each step as `Chrome: pass or fail, Firefox: pass or fail, Edge: pass or fail`.

**Re-run under decision VD-20 (this replaces the three-browser instruction above).** Run steps 11, 14, 15, 22, 37, 41, 42, 57 and 46 to 59 again in Microsoft Edge only, on the final build. Write the new result in Notes as "Re-run <date> (Edge): pass" or "Re-run <date> (Edge): fail", and keep the old note. Chrome and Firefox are not run by a person; this is an accepted risk (VD-20).

| Step | TC | Action | Expected | Result | Notes |
| --- | --- | --- | --- | --- | --- |
| 46 | TC-206 | Open the start page. The cursor is already in "Login name". Press Shift+Tab once. | A link "Skip to main content" appears and has a visible focus ring. | pass| Re-run 2026-11-28 (Edge, 11bc8f9): pass|
| 47 | TC-206 | Press Tab to reach "Login name" (or press it again if the cursor is already there), type `tessa.sample`, Tab, type the password, Tab to "Log in", press Enter. | Each field and the button show a visible focus ring. You are logged in and the item list opens. | pass| Re-run 2026-11-28 (Edge, 11bc8f9): pass |
| 48 | TC-206 | Press Tab through the header: product name, "Items", "Capture item", the account menu. Then back with Shift+Tab. | Every link and the menu are reached in a sensible order, each with a visible focus ring. Nothing traps the focus. | pass| Re-run 2026-11-28 (Edge, 11bc8f9): pass|
| 49 | TC-206 | Tab to the account menu (it shows Tessa's display name). Press Enter or Space. | The menu opens and shows "Change password", "Authenticator app", "Log out other sessions" and "Log out". | pass| Re-run 2026-11-28 (Edge, 11bc8f9): pass|
| 50 | TC-206 | Press Escape. | The menu closes and the focus returns to the menu title. | pass| Re-run 2026-11-28 (Edge, 11bc8f9): pass|
| 51 | TC-206 | Tab to "Capture item" and press Enter. Fill Title `Sample: keyboard item`, Description `Made-up keyboard test.` with Tab between fields. Choose Type with the arrow keys and Space. Choose Priority High with the arrow keys. Tab to "Capture item" and press Enter. | Every field and button shows a visible focus ring and is operable. The item page opens with "Item captured." | pass| Re-run 2026-11-28 (Edge, 11bc8f9): pass|
| 52 | TC-206 | Go to "Items". Tab to the "Status" selector and the "Type" selector, choose Status New with the arrow keys, Tab to "Apply filter" and press Enter. | The list shows only New items. If none match, "No items match this filter." appears and the filter controls stay. | pass| The "Move" column is hidden while a filter is set (as designed). Re-run 2026-11-28 (Edge, 11bc8f9): pass |
| 53 | TC-206 | Tab to "Clear filters" and press Enter. | The full list returns with the "Move" column. | pass| Re-run 2026-11-28 (Edge, 11bc8f9): pass|
| 54 | TC-206 | Tab to the "Down" button of the first High row. Press Enter. | The row moves down by one place. Focus stays on the same row's button. | pass| Re-run 2026-11-28 (Edge, 11bc8f9): pass|
| 55 | TC-206 | With the focus on a row's "Up" or "Down" button, press the Up arrow key and then the Down arrow key. | The row moves one place each time. At the top of the level, "Up" says "Already at the top of High." and changes nothing. | pass| Re-run 2026-11-28 (Edge, 11bc8f9): pass |
| 56 | TC-206 | Tab to the title of an item and press Enter. | The item page opens. | pass| Re-run 2026-11-28 (Edge, 11bc8f9): pass|
| 57 | TC-206 | On the item page of an item with status New (for example "Sample: keyboard item"), Tab to "Move to In progress" in "Status" and press Space. | The status changes to In progress. The page shows "Status changed to In progress." and the focus stays usable. | pass| Re-run 2026-11-28 (Edge, 11bc8f9): pass |
| 58 | TC-206 | Tab to "Image file", press Enter or Space and pick your picture with the keyboard in the file dialog, then Tab to "Upload" and press Enter. | The attachment is listed with the message "Attachment uploaded." | pass| Re-run 2026-11-28 (Edge, 11bc8f9): pass |
| 59 | TC-206 | Open the account menu and press Escape; then choose "Log out" with Tab and Enter. | You are logged out with "You have been logged out." No keyboard trap occurred anywhere. | pass| Re-run 2026-11-28 (Edge, 11bc8f9): pass |

## TC-207: Keyboard-only use in Safari on a Mac

Notes for the tester: Safari is untested under decision SD-19. If you have no Mac with Safari, do not run this case: write "not run, no Safari" in Notes of each step. The result of this case is then decided under SD-19 (accepted risk) and not by you. If you do have Safari, run the steps below in the current and the previous version if you can.

| Step | TC | Action | Expected | Result | Notes |
| --- | --- | --- | --- | --- | --- |
| 60 | TC-207 | In Safari open Settings, then Advanced, and turn on "Press Tab to highlight each item on a webpage". | The setting is on. | | Not run, no Safari |
| 61 | TC-207 | With the setting on, repeat steps 46 to 59 on the keyboard. | Every control is reached with Tab, operable with Enter or Space, shows a visible focus ring, and no keyboard trap occurs. The result holds for every control, as in the other browsers. | | Not run, no Safari |
| 62 | TC-207 | Turn the Safari setting off. Press Tab on the login page and on the item list. | Form controls (fields, buttons, selectors) are still reached with Tab. Links are skipped. | | Not run, no Safari |
| 63 | TC-207 | With the setting off, press Option+Tab on the item list. | The links (menu entries, item titles, "Capture item") are reached with Option+Tab. | | Not run, no Safari|

## Behaviour as built that you may notice

- Item and user pages work as described above. Changes a deviation made that you cannot see (security headers: decisions VD-06, VD-07, VD-09 and VD-10) are not tested here.
- A wrong current password on the Change password screen counts like a failed login (CD-05): five in a row lock the account for 15 minutes.
- Pressing "Save" on an edit form after the session expired takes you to the login page with the message "Your session has expired. Log in again. Changes you had not saved were not stored." (CD-06). This needs 30 idle minutes and is not a step here.
- The Audit log entry for a role change names the new role in lower case, for example `role_triager` (CD-12). Visible under "Audit log" after you change a role.
- The restore of a backup and replay of password resets (CD-20) is an operator task and is not part of this script.
