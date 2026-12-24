// swift-tools-version: 6.2
import PackageDescription
let package = Package(
    name: "VoiceIO", platforms: [.macOS(.v15)],
    dependencies: [.package(url: "https://github.com/FluidInference/FluidAudio.git", exact: "0.18.8", traits: [])],
    targets: [.executableTarget(name: "VoiceIO", dependencies: ["FluidAudio"], swiftSettings: [.swiftLanguageMode(.v5)])]
)
