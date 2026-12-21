// swift-tools-version: 5.9
import PackageDescription

let package = Package(
    name: "QuickStart",
    platforms: [.macOS(.v14)],
    dependencies: [.package(name: "MicaRunKit", path: "../../SDK")],
    targets: [
        .executableTarget(name: "QuickStart", dependencies: [
            .product(name: "MicaRunKit", package: "MicaRunKit")
        ])
    ]
)
