from ipaddress import IPv4Interface


def network_info(context):
    # Obtain the real Android interface, not a user-controlled Host header.
    result = dict(available=False, ip=None, netmask=None, network=None,
                  interface="--", dashboard_port=18080, dashboard_url=None)
    try:
        manager = context.getSystemService("connectivity")
        network = manager.getActiveNetwork()
        if network is None:
            return result
        props = manager.getLinkProperties(network)
        if props is None:
            return result
        addresses = props.getLinkAddresses()
        for i in range(addresses.size()):
            link = addresses.get(i)
            try:
                addr = IPv4Interface(str(link.getAddress().getHostAddress()) + "/" + str(link.getPrefixLength()))
            except ValueError:
                continue
            if addr.ip.is_loopback or addr.ip.is_unspecified or addr.ip.is_link_local or addr.ip.is_multicast:
                continue
            result.update(available=True, ip=str(addr.ip), netmask=str(addr.netmask),
                          network=str(addr.network), interface=str(props.getInterfaceName()),
                          dashboard_url=f"http://{addr.ip}:18080/")
            break
    except Exception:
        # Network can disappear while Android changes interfaces.
        pass
    return result
