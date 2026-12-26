"""Вспомогательные функции для проверки опциональных компонентов VPS."""


def is_xray_installed(binary, config_exists, unit_exists):
    """Определяет, установлен ли Xray как опциональный компонент."""
    return bool(binary or config_exists or unit_exists)


def is_awg_installed(binary, interfaces):
    """Определяет, установлен ли AmneziaWG как опциональный компонент."""
    return bool(binary or interfaces)


def traffic_timer_status(
    xray_installed,
    awg_installed,
    timer_enabled,
    timer_active,
    hysteria_installed=False,
):
    """Определяет статус сборщика трафика с учетом установленных протоколов."""
    if not (xray_installed or awg_installed or hysteria_installed):
        return "skip"

    if timer_enabled and timer_active:
        return "ok"

    return "warn"

def detect_input_policy(iptables_rules="", nft_rules=""):
    """Return the combined default policy of the host INPUT base chains."""
    import re

    iptables_policy = None
    for line in iptables_rules.splitlines():
        match = re.match(r"^:INPUT\s+(ACCEPT|DROP)\b", line.strip(), re.IGNORECASE)
        if match:
            iptables_policy = match.group(1).upper()
            break

    in_input_chain = False
    depth = 0
    nft_policies = []
    for line in nft_rules.splitlines():
        stripped = line.strip()
        if re.match(r"^chain\s+input\s*\{", stripped):
            in_input_chain = True
            depth = stripped.count("{") - stripped.count("}")
            policy = re.search(r"\bpolicy\s+(accept|drop)\b", stripped, re.IGNORECASE)
            if policy:
                nft_policies.append(policy.group(1).upper())
            continue
        if in_input_chain:
            policy = re.search(r"\bpolicy\s+(accept|drop)\b", stripped, re.IGNORECASE)
            if policy:
                nft_policies.append(policy.group(1).upper())
            depth += stripped.count("{") - stripped.count("}")
            if depth <= 0:
                in_input_chain = False

    policies = set(nft_policies)
    if iptables_policy:
        policies.add(iptables_policy)
    if not policies:
        return "UNKNOWN"
    if len(policies) > 1:
        return "MIXED"
    return policies.pop()


def nft_input_port_accept(firewall, proto, port):
    """Recognize an accept rule inside an nftables input base chain."""
    import re

    in_input_chain = False
    depth = 0
    for line in firewall.splitlines():
        stripped = line.strip()
        if re.match(r"^chain\s+input\s*\{", stripped):
            in_input_chain = True
            depth = stripped.count("{") - stripped.count("}")
            continue
        if in_input_chain:
            if (
                re.search(rf"\b{re.escape(proto)}\b", stripped)
                and re.search(rf"\bdport\s+{re.escape(str(port))}\b", stripped)
                and re.search(r"\baccept\b", stripped, re.IGNORECASE)
            ):
                return True
            depth += stripped.count("{") - stripped.count("}")
            if depth <= 0:
                in_input_chain = False
    return False

def detect_input_policy(iptables_rules="", nft_rules=""):
    """Return the combined default policy of the host INPUT base chains."""
    import re

    iptables_policy = None
    for line in iptables_rules.splitlines():
        match = re.match(r"^:INPUT\s+(ACCEPT|DROP)\b", line.strip(), re.IGNORECASE)
        if match:
            iptables_policy = match.group(1).upper()
            break

    in_input_chain = False
    depth = 0
    nft_policies = []
    for line in nft_rules.splitlines():
        stripped = line.strip()
        if re.match(r"^chain\s+input\s*\{", stripped):
            in_input_chain = True
            depth = stripped.count("{") - stripped.count("}")
            policy = re.search(
                r"\bpolicy\s+(accept|drop)\b", stripped, re.IGNORECASE
            )
            if policy:
                nft_policies.append(policy.group(1).upper())
            continue
        if in_input_chain:
            policy = re.search(
                r"\bpolicy\s+(accept|drop)\b", stripped, re.IGNORECASE
            )
            if policy:
                nft_policies.append(policy.group(1).upper())
            depth += stripped.count("{") - stripped.count("}")
            if depth <= 0:
                in_input_chain = False

    policies = set(nft_policies)
    if iptables_policy:
        policies.add(iptables_policy)
    if not policies:
        return "UNKNOWN"
    if len(policies) > 1:
        return "MIXED"
    return policies.pop()


def nft_input_port_accept(firewall, proto, port):
    """Recognize an accept rule inside an nftables input base chain."""
    import re

    in_input_chain = False
    depth = 0
    for line in firewall.splitlines():
        stripped = line.strip()
        if re.match(r"^chain\s+input\s*\{", stripped):
            in_input_chain = True
            depth = stripped.count("{") - stripped.count("}")
            continue
        if in_input_chain:
            if (
                re.search(rf"\b{re.escape(proto)}\b", stripped)
                and re.search(rf"\bdport\s+{re.escape(str(port))}\b", stripped)
                and re.search(r"\baccept\b", stripped, re.IGNORECASE)
            ):
                return True
            depth += stripped.count("{") - stripped.count("}")
            if depth <= 0:
                in_input_chain = False
    return False


def nft_input_port_drop(firewall, proto, port):
    """Recognize a drop rule for a port inside an nftables input base chain."""
    import re

    in_input_chain = False
    depth = 0
    for line in firewall.splitlines():
        stripped = line.strip()
        if re.match(r"^chain\s+input\s*\{", stripped):
            in_input_chain = True
            depth = stripped.count("{") - stripped.count("}")
            continue
        if in_input_chain:
            if (
                re.search(rf"\b{re.escape(proto)}\b", stripped)
                and re.search(rf"\bdport\s+{re.escape(str(port))}\b", stripped)
                and re.search(r"\bdrop\b", stripped, re.IGNORECASE)
            ):
                return True
            depth += stripped.count("{") - stripped.count("}")
            if depth <= 0:
                in_input_chain = False
    return False

