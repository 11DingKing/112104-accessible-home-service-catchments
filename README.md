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

## 可达性试算

`analysis/` 是纯标准库的可重复分析引擎，`run.py` 是命令行入口；道路施工方案、家庭候选位置或班期调整后重跑即可，全部判定可在 JSON 中追溯。

```sh
python3 -I run.py run                # 跑全部情景，写出 reports/ 下的 JSON 与 Markdown
python3 -I run.py compare            # 情景比较汇总
python3 -I run.py street 西坡        # 按街区查居民为什么暂时用不上服务
python3 -I run.py household H025     # 逐家庭、逐班次、逐候选点的去返程证据
python3 -I run.py agreements         # 跨区名额可签约性评估（含已确认名额的生效前核对）
python3 -I run.py decision           # 签约建议与保底缺口决策摘要
python3 -I -m unittest discover -s tests -v
```

口径要点（与会议结论一一对应）：

- **有向路网、去返分开**：去程沿正向边、返程沿反向边分别跑最短路；`return_required=1` 时同时卡 `max_outbound` 与 `max_round_trip`，不强制返程的服务也单独记录“能去不能回”。
- **生效日期与班期**：边和名额都按情景日期（含端点）、band、封闭桥梁、通行方式过滤；路网方向不对称，没有反向记录就不能反向通行。
- **不确定地址三级分类**：候选点全部可达=确实可达、部分=可能可达、全不可达=无证据；共享 `location_group` 按同一候选解释联合枚举，人口覆盖给最坏/最好区间，保底只认最坏解释。
- **容量不重复计算**：保底单位硬预留，确认名额先于拟议名额在保底之外扣减，无法全额兑现即标记 `capacity_shortfall`；本区净容量与实际借出之和恒等于班次容量，同一家庭只占一个名额、只计一份人口。
- **缺口分开列示**：服务级地理障碍表把位置不确定、道路未覆盖、服务明确超时按同一批人口与同一条件完全分开；容量分配后的未落实家庭再按主因分类。
- **签约纪律**：仅在有利地址解释下成立的改善标为有条件，不能作为签约保障；已确认名额在生效情景下仍重算，已承诺区的缺口显式列出。

## 交换表

- `network.csv`。定向道路边。bridge 标识可按情景关闭的通道，band 为适用班期。 主键由 `edge` 确定。
- `households.csv`。匿名家庭位置候选集、服务可达条件和人口数。 主键由 `household` 确定。
- `service_access.csv`。服务移动车辆或步行通行类型、时限及返程条件。return_required=1 时同一班段内要能回站。 主键由 `service`、`client_group` 确定。
- `service_sites.csv`。上门站点位置、实际班段容量以及可服务的类型。capacity 是每个登记班段能承诺的家庭数。 主键由 `slot` 确定。
- `base_commitments.csv`。现行已确认服务的占用与适用周期。 主键由 `commitment` 确定。
- `agreements.csv`。正在评议的共用时段及既有结论。一个 slot 最多可使用可分出的真实额度。 主键由 `offer` 确定。
- `planning_floors.csv`。按区、服务方式、班段和重点人群确立的最低可保障人口比例。 主键由 `street`、`service`、`band`、`client_group` 确定。
- `scenarios.csv`。规划情景及其拟包含的站点、通道关闭和可评议方案。现行约定仍要单独核对。 主键由 `scenario` 确定。
