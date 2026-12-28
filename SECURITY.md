# Security policy

Only the [latest release](https://github.com/SoftHamzzi/GameAssetHub/releases/latest) is supported for security fixes.

## Report privately

Use [GitHub private vulnerability reporting](https://github.com/SoftHamzzi/GameAssetHub/security/advisories/new). Do not open a public issue or pull request. Include the hub version, affected feature, and impact. Remove credentials and use sample data instead of private assets. Maintainers review reports on a best-effort basis.

## Scope

Game Asset Hub is a local tool whose server listens on loopback only. When its user turns on phone access for a project, Tailscale passes requests from that private network to it. The hub accepts them only at the one private address the user turned on, only from a device of that network, and only while Tailscale reports the address as private; anything that arrives through Tailscale Funnel is refused. Those devices can read assets, save reviews and deliver them, and keep collections and searches. Everything else, such as uploads, settings, plugins and updates, works only on the computer that runs the hub. A plain TCP forward to the port that the user sets up by hand looks like the computer itself and is not covered. Report bugs that allow access to files outside configured roots (such as path traversal), unauthorized reads or changes through the local HTTP server, or unintended access or actions through the MCP bridge to AI sessions. Also report a [plugin](docs/plugins.md#how-far-to-trust-a-plugin) that can do more than the user allowed, apart from the limits listed there. Access intentionally granted to a trusted MCP client is not itself a vulnerability.

## Notifications

Review notifications are off until a user turns them on for a device. From then on the hub sends one empty HTTPS message per device for each batch of review requests or questions, directly to the push service that the device's browser chose: Google (`fcm.googleapis.com`), Microsoft (`*.notify.windows.com`), Apple (`*.push.apple.com`) or Mozilla (`updates.push.services.mozilla.com`). It sends to no other host name, checks the TLS certificate for that name and follows no redirect. It uses the proxy set on the computer, if there is one, and does not check which internet address the name leads to.

- **The service can see** the computer's internet address, which registered browser is woken, when and how often, how long the message stays valid, the hub's public signing key and this project's GitHub address as the contact. The same key is used for all devices of one hub, so a service can tell that two of its registrations belong to the same hub.
- **It cannot see** asset names, notes, pictures, the number of requests, the project's name or the hub's private address. The device asks the hub itself for the number, over the private network.
- **On the computer**, the signing key and the device addresses are in `notifications/` in the hub's state folder. On Windows the key is encrypted for the signed-in Windows user; elsewhere only its owner can read the file. Neither is written to a log or sent to a page. Do not share that folder: a push address with the key is enough to wake that device.
- **Who can use it:** devices allowed through phone access can register themselves and see and remove the names of all registered devices. A test goes only to the device that asks for it: it has to send its own push address, which the hub never names to anyone.
