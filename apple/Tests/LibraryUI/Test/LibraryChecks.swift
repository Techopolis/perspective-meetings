#if targetEnvironment(simulator)
import XCTest

// Run on a disposable simulator without signed-in accounts. See docs/testing.md.
final class LibraryChecks: XCTestCase {
    @MainActor func testLibraries() throws {
        continueAfterFailure = false
        let app = XCUIApplication(bundleIdentifier: "online.techopolis.Perspective-Meetings")
        app.launch()
        func tap(_ label: String) {
            let el = app.buttons[label].firstMatch
            XCTAssertTrue(el.waitForExistence(timeout: 6), label)
            el.tap()
        }
        if app.buttons["Return to Synced Library"].waitForExistence(timeout: 2) {
            tap("Return to Synced Library")
        }
        tap("More commands")
        tap("Open On-Device Library")
        XCTAssertTrue(app.buttons["Return to Synced Library"].waitForExistence(timeout: 6))
        tap("New Folder")
        let f = app.textFields["Name"].firstMatch
        XCTAssertTrue(f.waitForExistence(timeout: 5))
        f.tap()
        let name = "Test" + String(UUID().uuidString.prefix(6))
        f.typeText(name)
        tap("Save")
        let folder = app.buttons.matching(NSPredicate(format: "label CONTAINS %@", name)).firstMatch
        XCTAssertTrue(folder.waitForExistence(timeout: 5))
        tap("Return to Synced Library")
        XCTAssertTrue(folder.waitForNonExistence(timeout: 5))
        tap("More commands")
        tap("Open On-Device Library")
        XCTAssertTrue(folder.waitForExistence(timeout: 5))
        tap("More commands")
        tap("Backup and Recovery…")
        let library = app.switches.matching(NSPredicate(format: "label CONTAINS 'Trash'")).firstMatch
        XCTAssertTrue(library.waitForExistence(timeout: 5))
        let status = app.staticTexts.matching(NSPredicate(format: "label BEGINSWITH 'Using the on-device meeting library'")).firstMatch
        XCTAssertTrue(status.exists)
        tap("Done")
        tap("Return to Synced Library")
        tap("More commands")
        tap("Backup and Recovery…")
        let synced = app.staticTexts.matching(NSPredicate(format: "label BEGINSWITH 'Using the synced library'")).firstMatch
        XCTAssertTrue(synced.waitForExistence(timeout: 5))
        XCTAssertFalse(status.exists)
    }
}
#endif
