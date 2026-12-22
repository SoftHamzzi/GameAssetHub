# Security policy

Only the [latest release](https://github.com/SoftHamzzi/GameAssetHub/releases/latest) is supported for security fixes.

## Report privately

Use [GitHub private vulnerability reporting](https://github.com/SoftHamzzi/GameAssetHub/security/advisories/new). Do not open a public issue or pull request. Include the hub version, affected feature, and impact. Remove credentials and use sample data instead of private assets. Maintainers review reports on a best-effort basis.

## Scope

Game Asset Hub is a local, loopback-only tool. Report bugs that allow access to files outside configured roots (such as path traversal), unauthorized reads or changes through the local HTTP server, or unintended access or actions through the MCP bridge to AI sessions. Access intentionally granted to a trusted MCP client is not itself a vulnerability.
