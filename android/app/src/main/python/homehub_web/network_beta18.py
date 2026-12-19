from ipaddress import IPv4Interface
import re


def lan_interface(context):
    """Return the active IPv4 Wi-Fi/Ethernet interface or None, fail closed."""
    try:
        manager = context.getSystemService('connectivity')
        network = manager.getActiveNetwork()
        if network is None: return None
        caps = manager.getNetworkCapabilities(network)
        # Android NetworkCapabilities: WIFI=1, ETHERNET=3, VPN=4.
        if caps is None or caps.hasTransport(4) or not (caps.hasTransport(1) or caps.hasTransport(3)):
            return None
        props = manager.getLinkProperties(network)
        if props is None: return None
        name = str(props.getInterfaceName())
        if name in ('lo','None','null','--') or not re.fullmatch(r'[A-Za-z0-9_.-]{1,32}',name):
            return None
        addresses = props.getLinkAddresses()
        for i in range(addresses.size()):
            link = addresses.get(i)
            try:
                addr = IPv4Interface(str(link.getAddress().getHostAddress())+'/'+str(link.getPrefixLength())).ip
            except ValueError:
                continue
            if not (addr.is_loopback or addr.is_unspecified or addr.is_link_local or addr.is_multicast):
                return name if network.equals(manager.getActiveNetwork()) else None
    except Exception:
        pass
    return None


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
