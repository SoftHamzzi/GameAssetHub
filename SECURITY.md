# Security policy

Only the [latest release](https://github.com/SoftHamzzi/GameAssetHub/releases/latest) is supported for security fixes.

## Report privately

Use [GitHub private vulnerability reporting](https://github.com/SoftHamzzi/GameAssetHub/security/advisories/new). Do not open a public issue or pull request. Include the hub version, affected feature, and impact. Remove credentials and use sample data instead of private assets. Maintainers review reports on a best-effort basis.

## Scope

Game Asset Hub is a local tool whose server listens on loopback only. When its user turns on phone access for a project, Tailscale passes requests from that private network to it. The hub accepts them only at the one private address the user turned on, only from a device of that network, and only while Tailscale reports the address as private; anything that arrives through Tailscale Funnel is refused. Those devices can read assets, save reviews and deliver them, and keep collections and searches. Everything else, such as uploads, settings, plugins and updates, works only on the computer that runs the hub. A plain TCP forward to the port that the user sets up by hand looks like the computer itself and is not covered. Report bugs that allow access to files outside configured roots (such as path traversal), unauthorized reads or changes through the local HTTP server, or unintended access or actions through the MCP bridge to AI sessions. Also report a [plugin](docs/plugins.md#how-far-to-trust-a-plugin) that can do more than the user allowed, apart from the limits listed there. Access intentionally granted to a trusted MCP client is not itself a vulnerability.
