"""Resolve a request address without trusting client-supplied proxy headers."""
import ipaddress


def resolve_client_ip(peer, forwarded_for=None, trusted_proxy_cidrs=()):
    """Use X-Forwarded-For only when the TCP peer is a configured trusted proxy.

    Walk from the nearest forwarded hop toward the client, skipping trusted
    proxies. This prevents a client-supplied prefix from choosing its own rate
    limit key. With no proxy network configured, the socket peer is used.
    """
    try:
        peer_ip = ipaddress.ip_address(peer)
        trusted = tuple(ipaddress.ip_network(value, strict=False)
                        for value in trusted_proxy_cidrs)
    except ValueError:
        return str(peer)
    if not any(peer_ip in network for network in trusted) or not forwarded_for:
        return str(peer_ip)
    try:
        hops = [ipaddress.ip_address(part.strip()) for part in forwarded_for.split(",")]
    except ValueError:
        return str(peer_ip)
    hops.append(peer_ip)
    index = len(hops) - 2
    while index >= 0 and any(hops[index] in network for network in trusted):
        index -= 1
    return str(hops[index]) if index >= 0 else str(peer_ip)
