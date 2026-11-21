# 上门服务可达性与跨区共用服务时段试算

区规划会议用于比较服务站可达范围的业务路网、人口及班期交换表。 所有人员、服务机构和业务凭证均为合成资料。

所有距离判断使用道路通行分钟。band 为政策时段而非实际钟点；逗号列之外的多值字段用 | 分隔。路网有方向，明确提供双向记录才可双向使用。位置没有相对概率，候选点必须都纳入，成员设置的相同 location_group 代表共享同一个不确定地址。

## 资料查阅

需要 Python 3.11.2，查看资料与运行资料检查只用标准库。CSV 使用 UTF-8，首行为字段名。空字段表示该项未填写或不适用，具体含义按各表约定。

```sh
python3 catalog.py
python3 -m unittest discover -s tests -v
```

例如，`python3 catalog.py --table network` 可读取该表原始记录。资料检查核对结构、唯一键及部分业务引用。

## 交换表

- `network.csv`。定向道路边。bridge 标识可按情景关闭的通道，band 为适用班期。 主键由 `edge` 确定。
- `households.csv`。匿名家庭位置候选集、服务可达条件和人口数。 主键由 `household` 确定。
- `service_access.csv`。服务移动车辆或步行通行类型、时限及返程条件。return_required=1 时同一班段内要能回站。 主键由 `service`、`client_group` 确定。
- `service_sites.csv`。上门站点位置、实际班段容量以及可服务的类型。capacity 是每个登记班段能承诺的家庭数。 主键由 `slot` 确定。
- `base_commitments.csv`。现行已确认服务的占用与适用周期。 主键由 `commitment` 确定。
- `agreements.csv`。正在评议的共用时段及既有结论。一个 slot 最多可使用可分出的真实额度。 主键由 `offer` 确定。
- `planning_floors.csv`。按区、服务方式、班段和重点人群确立的最低可保障人口比例。 主键由 `street`、`service`、`band`、`client_group` 确定。
- `scenarios.csv`。规划情景及其拟包含的站点、通道关闭和可评议方案。现行约定仍要单独核对。 主键由 `scenario` 确定。
