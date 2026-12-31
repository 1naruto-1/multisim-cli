"""电气网络按名称归并，图形连通性按 ID 检查；显示名不能区分多个地符号或同名连接器。"""
from collections import defaultdict
from functools import cached_property

from . import xmlio
from .schematic import Schematic, identity


class _Connections:
    def __init__(self):
        self.parent = {}

    def find(self, key):
        parent = self.parent
        parent.setdefault(key, key)
        while parent[key] != key:
            parent[key] = parent[parent[key]]
            key = parent[key]
        return key

    def join(self, a, b):
        self.parent[self.find(a)] = self.find(b)


class Circuit(Schematic):
    def comp_name(self, comp_id):
        it = self.comps.get(comp_id)
        return xmlio.unasc(it[0].get("LocalName")) if it is not None else "?"

    def port_label(self, port_id):
        port = self.ports[port_id][0]
        return f"{self.comp_name(port.get('Component'))}.{xmlio.unasc(port.get('LocalName'))}"

    @cached_property
    def net_ports(self):
        ports = defaultdict(set)
        for node_id, name in self.node_names.items():
            node = self.nodes[node_id][0]
            ports[name].update(p.get("CiID") for p in node.findall("Ports/Item") if p.get("CiID") in self.ports)
        return dict(ports)

    def electrical_nets(self):
        """对外按位号输出所有端口，含隐藏电源脚，不含接地符号。"""
        return {net: {label for p in ports if not (label := self.port_label(p)).startswith("0.")}
                for net, ports in self.net_ports.items()}

    @cached_property
    def _connectors(self):
        labels = [item for cls in ("CVirtualConnector", "CIITHierConnector")
                  for item in self.by_class.get(cls, ())]
        return self.pin_connector_ports(), self._connector_ports(labels)

    @cached_property
    def _supply_ports(self):
        # VCC.VCC 等全局电源符号可以单独存在。普通电压源（V1.1）没有这种语义。
        rails = {"vcc", "vdd", "vss", "vee", "gnd"}
        supplies = set()
        for port, item in self.ports.items():
            pin = xmlio.unasc(item[0].get("LocalName")).lower()
            owner = item[0].get("Component")
            if pin not in rails or owner not in self.comps:
                continue
            part = identity(self.comps[owner][0])
            if self.comp_name(owner).lower() == pin or (part and part[1] == "POWER_SOURCES"):
                supplies.add(port)
        return supplies

    def _bridges(self, connected, labels):
        for key, port in connected.items():
            if key in labels or port in self._supply_ports:
                owner = self.ports[port][0].get("Component")
                name = self.comp_name(owner).lower()
                if name and name != "?":
                    yield key, ("label", name)
        for pin, line in self.bus_entries():
            yield pin.get("ID"), ("bus", line)

    def _islands(self):
        graph = _Connections()
        for key, item in self.items.items():
            if item.get("Class") == "CODPinComp":
                for link in item[0].findall("ConnectList/Item"):
                    if link.get("ID"):
                        graph.join(key, link.get("ID"))
        wires = []
        for item in self.wires.values():
            a, b = item[0].get("Connect1"), item[0].get("Connect2")
            if a and b:
                graph.join(a, b)
                wires.append((a, self.node_names.get(item[0].get("Node"))))

        # 孤立的外部端子也有 ConnectList，不代表引脚已经接到导线上。
        pins, labels = self._connectors
        wired = {graph.find(a): name for a, name in wires}
        connected = {key: port for key, port in (pins | labels).items()
                     if key and port in self.ports and graph.find(key) in wired}
        # 只有同一电气网络内的同名标签/总线入口才桥接；图形相同不能推断不同电气网络短路。
        bridges = {}
        for key, token in self._bridges(connected, labels):
            net = wired.get(graph.find(key))
            if net is not None:
                graph.join(key, bridges.setdefault((net, token), key))

        groups, wire_nets = defaultdict(set), defaultdict(set)
        for key, port in connected.items():
            groups[graph.find(key)].add(port)
        for key, name in wires:
            wire_nets[graph.find(key)].add(name)
        return groups, wire_nets

    def graphic_groups(self):
        groups, _ = self._islands()
        return [{self.port_label(p) for p in group} for group in groups.values()]

    def connectivity_problems(self):
        groups, wire_nets = self._islands()
        owners = defaultdict(set)
        for net, ports in self.net_ports.items():
            for port in ports:
                owners[port].add(net)

        _, labels = self._connectors
        label_ports = set(labels.values())
        problems = []
        positions = {}
        for key, group in groups.items():
            names = wire_nets[key].copy()
            for port in group:
                positions[port] = key
                # 个别虚拟连接器没有独立的 CiNode 引用，网络由相连导线给出。
                if owners[port] or port not in label_ports:
                    names.update(owners[port] or {None})
            if len(names) > 1:
                members = sorted(self.port_label(p) for p in group)
                problems.append(f"导线把不同网络连在了一起：{members} 分属 {sorted(n or '?' for n in names)}")

        # 不能从连接器反推可见性：连接器缺失本身就是需要检出的断线。
        visible = {pin.get("PortID") for pin in self._visible_pins(self.symbols.values())} | label_ports
        for net, ports in self.net_ports.items():
            required = ports & visible
            if len(required) < 2:   # 单脚悬空由 check 发警告，隐藏电源脚没有图形接线
                continue
            missing = required - positions.keys() - self._supply_ports
            if missing:
                problems.append(f"网络 {net} 的引脚未接入导线：{sorted(self.port_label(p) for p in missing)}")
            islands = {positions[p] for p in required if p in positions}
            if net.rsplit(":", 1)[-1] != "0" and len(islands) > 1:
                segments = sorted(sorted(self.port_label(p) for p in groups[k]) for k in islands)
                problems.append(f"网络 {net} 在图上断成了 {len(islands)} 段：{segments}")
        return problems
