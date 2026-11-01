//
//  Perspective_MeetingsApp.swift
//  Perspective Meetings
//
//  Created by Michael Doise on 4/6/24.
//

import SwiftUI
import SwiftData
import Intents
import CoreSpotlight
#if targetEnvironment(macCatalyst)
import UIKit
#endif

class AppDelegate: NSObject, UIApplicationDelegate {
    #if targetEnvironment(macCatalyst)
    override func responds(to aSelector: Selector!) -> Bool {
        let selectors = [
            NSSelectorFromString("applicationShouldTerminateAfterLastWindowClosed:"),
            NSSelectorFromString("_handleWindowAction:")
        ]
        return selectors.contains(aSelector) || super.responds(to: aSelector)
    }
    
    @objc func applicationShouldTerminateAfterLastWindowClosed(_ sender: Any) -> Bool {
        return false
    }
    
    func application(_ application: UIApplication, didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]? = nil) -> Bool {
        // Set activation policy to regular to show in dock
        let selector = NSSelectorFromString("setActivationPolicy:")
        let nsapp = NSClassFromString("NSApplication")?.value(forKey: "sharedApplication") as? NSObject
        nsapp?.perform(selector, with: 0) // NSApplicationActivationPolicyRegular = 0
        
        return true
    }
    
    func application(_ application: UIApplication, configurationForConnecting connectingSceneSession: UISceneSession, options: UIScene.ConnectionOptions) -> UISceneConfiguration {
        let config = UISceneConfiguration(name: nil, sessionRole: connectingSceneSession.role)
        config.delegateClass = SceneDelegate.self
        return config
    }
    #endif
}

#if targetEnvironment(macCatalyst)
class SceneDelegate: UIResponder, UIWindowSceneDelegate {
    func windowScene(_ windowScene: UIWindowScene, performActionFor shortcutItem: UIApplicationShortcutItem, completionHandler: @escaping (Bool) -> Void) {
        completionHandler(true)
    }
    
    func scene(_ scene: UIScene, willConnectTo session: UISceneSession, options connectionOptions: UIScene.ConnectionOptions) {
        guard let windowScene = scene as? UIWindowScene else { return }
        windowScene.titlebar?.titleVisibility = .visible
        windowScene.titlebar?.toolbar?.isVisible = true
    }
}
#endif

@main
struct Perspective_MeetingsApp: App {
    @UIApplicationDelegateAdaptor(AppDelegate.self) var appDelegate
    let modelContainer: ModelContainer
    
    init() {
        do {
            let schema = Schema([Item.self, Folder.self])
            
            let modelConfiguration = ModelConfiguration(
                schema: schema,
                isStoredInMemoryOnly: false,
                allowsSave: true,
                cloudKitDatabase: .private("iCloud.Meetings")
            )
            modelContainer = try ModelContainer(for: schema, configurations: [modelConfiguration])
        } catch {
            fatalError("Could not initialize ModelContainer: \(error)")
        }
    }
    
    var body: some Scene {
        WindowGroup {
            ContentView()
                .modelContainer(modelContainer)
                .onContinueUserActivity("online.techopolis.meeting") { userActivity in
                    handleUserActivity(userActivity)
                }
                .task {
                    await cleanupStaleActivities()
                }
        }
        #if targetEnvironment(macCatalyst)
        .commands {
            CommandGroup(replacing: .newItem) {
                Button("New Meeting") {
                    NotificationCenter.default.post(name: NSNotification.Name("ShowAddMeetingSheet"), object: nil)
                }
                .keyboardShortcut("n", modifiers: .command)
                
                Button("New Folder") {
                    NotificationCenter.default.post(name: NSNotification.Name("ShowNewFolderAlert"), object: nil)
                }
                .keyboardShortcut("n", modifiers: [.command, .shift])
                
                Button("New Window") {
                    openNewWindow()
                }
                .keyboardShortcut("w", modifiers: [.command, .shift])
            }
        }
        #endif
    }
    
    #if targetEnvironment(macCatalyst)
    private func openNewWindow() {
        guard let scene = UIApplication.shared.connectedScenes.first as? UIWindowScene else {
            return
        }
        
        let window = UIWindow(windowScene: scene)
        let hostingController = UIHostingController(rootView: ContentView().modelContainer(modelContainer))
        window.rootViewController = hostingController
        window.makeKeyAndVisible()
    }
    #endif
    
    private func handleUserActivity(_ userActivity: NSUserActivity) {
        // If we have a webpage URL, try to open it directly
        if let url = userActivity.webpageURL {
            UIApplication.shared.open(url)
            return
        }
        
        // Try to find the meeting by activity ID
        if let activityId = userActivity.userInfo?["id"] as? String {
            let descriptor = FetchDescriptor<Item>(
                predicate: #Predicate<Item> { item in
                    item.activityId == activityId
                }
            )
            
            do {
                let items = try modelContainer.mainContext.fetch(descriptor)
                if let item = items.first, let link = item.link {
                    UIApplication.shared.open(URL(string: link)!)
                }
            } catch {
                print("Failed to fetch meeting: \(error)")
            }
        }
    }
    
    private func cleanupStaleActivities() async {
        let descriptor = FetchDescriptor<Item>()
        let searchableIndex = CSSearchableIndex.default()
        
        do {
            // Delete all items with our domain identifier
            try await searchableIndex.deleteSearchableItems(withDomainIdentifiers: ["online.techopolis.meeting"])
            
            // Also delete any items that might have been indexed without a domain identifier
            try await searchableIndex.deleteAllSearchableItems()
            
            // Deactivate any existing user activities
            await NSUserActivity.deleteAllSavedUserActivities()
            
            // Get current items
            let context = modelContainer.mainContext
            let items = try context.fetch(descriptor)
            
            // Re-index existing items
            for item in items {
                if let link = item.link?.trimmingCharacters(in: .whitespacesAndNewlines),
                   !link.isEmpty,
                   let name = item.name {
                    let activityId = item.activityId ?? UUID().uuidString
                    
                    // Create searchable item
                    let attributeSet = CSSearchableItemAttributeSet(contentType: .content)
                    attributeSet.title = "Join \(name)"
                    attributeSet.contentDescription = "Meeting Link: \(link)"
                    attributeSet.identifier = activityId
                    attributeSet.path = link
                    
                    let searchableItem = CSSearchableItem(
                        uniqueIdentifier: activityId,
                        domainIdentifier: "online.techopolis.meeting",
                        attributeSet: attributeSet
                    )
                    
                    // Index the item
                    try await searchableIndex.indexSearchableItems([searchableItem])
                    
                    // Function to create a URL with a valid scheme
                    func createValidURL(from string: String) -> URL? {
                        // First try creating URL directly
                        if let url = URL(string: string) {
                            // If URL has a valid scheme, use it
                            if let scheme = url.scheme, !scheme.isEmpty {
                                return url
                            }
                            
                            // If URL is valid but missing scheme, try adding https://
                            if let httpsURL = URL(string: "https://" + string) {
                                return httpsURL
                            }
                        }
                        
                        // If the string doesn't contain ://, try prepending https://
                        if !string.contains("://") {
                            if let url = URL(string: "https://" + string) {
                                return url
                            }
                        }
                        
                        return nil
                    }
                    
                    // Try to create a valid URL
                    guard let validURL = createValidURL(from: link) else {
                        print("Failed to create activity: could not create valid URL with scheme for \(name)")
                        continue
                    }
                    
                    // Final validation check
                    guard let scheme = validURL.scheme, !scheme.isEmpty else {
                        print("Failed to create activity: final URL scheme validation failed for \(name)")
                        continue
                    }
                    
                    // Create and donate user activity
                    let activity = NSUserActivity(activityType: "online.techopolis.meeting")
                    activity.title = "Join \(name)"
                    activity.userInfo = ["id": activityId]
                    activity.isEligibleForSearch = true
                    activity.isEligibleForPrediction = true
                    activity.webpageURL = validURL
                    activity.persistentIdentifier = activityId
                    activity.becomeCurrent()
                    
                    // Store the activity ID
                    if item.activityId == nil {
                        item.activityId = activityId
                    }
                }
            }
            
            print("Cleaned up and re-indexed \(items.count) meetings")
        } catch {
            print("Failed to cleanup activities: \(error)")
        }
    }
}
