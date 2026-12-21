// swift-tools-version: 5.9
import PackageDescription

let package = Package(
    name: "MicaRunKit",
    platforms: [.macOS(.v14)],
    products: [
        .library(name: "MicaRunKit", targets: ["MicaRunKit"]),
        .executable(name: "micactl", targets: ["MicaCLI"])
    ],
    targets: [
        .target(name: "MicaRunKit"),
        .executableTarget(name: "MicaCLI", dependencies: ["MicaRunKit"]),
        .testTarget(name: "MicaRunKitTests", dependencies: ["MicaRunKit"])
    ]
)
