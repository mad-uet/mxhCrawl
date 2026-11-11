import argparse
import json
import os
import sys
from pathlib import Path
from typing import cast

from .accuracy import accuracy_report, draw_sample
from .collection import ACTION_KINDS, Plan, collect


def main() -> int:
    parser = argparse.ArgumentParser(description="Thu thập và tra cứu nhiệm kỳ giữ chức")
    commands = parser.add_subparsers(dest="command", required=True)
    collect_command = commands.add_parser("collect", help="Lưu nguồn và kết quả trích xuất")
    collect_command.add_argument("plan", type=Path)
    collect_command.add_argument("output", type=Path)
    collect_command.add_argument("--batch-size", type=int, default=1, help="Số trang trong một truy vấn MediaWiki")
    rebuild_command = commands.add_parser("rebuild", help="Nạp nhiệm kỳ đã duyệt vào Neo4j")
    rebuild_command.add_argument("collection", type=Path)
    rebuild_command.add_argument("review", type=Path)
    lookup_command = commands.add_parser("lookup", help="Tra nhiệm kỳ đã duyệt theo mã cán bộ")
    lookup_command.add_argument("snapshot")
    lookup_command.add_argument("person_id")
    actions_command = commands.add_parser("lookup-actions", help="Tra quyết định nhân sự đã duyệt")
    actions_command.add_argument("snapshot")
    action_endpoint = actions_command.add_mutually_exclusive_group(required=True)
    action_endpoint.add_argument("--person-id")
    action_endpoint.add_argument("--agency-id")
    actions_command.add_argument("--kind", choices=ACTION_KINDS)
    counts_command = commands.add_parser("graph-counts", help="Kiểm đếm một bản đồ thị đã dựng")
    counts_command.add_argument("snapshot")
    edges_command = commands.add_parser("graph-edges", help="Xuất danh sách cạnh và bằng chứng của một bản đồ thị")
    edges_command.add_argument("snapshot")
    sample_command = commands.add_parser("accuracy-sample", help="Lấy mẫu cạnh từ bản đồ thị đã chốt")
    sample_command.add_argument("edges", type=Path)
    sample_command.add_argument("counts", type=Path)
    sample_command.add_argument("--edges-sha256", required=True)
    sample_command.add_argument("--seed", type=int, required=True)
    report_command = commands.add_parser("accuracy-report", help="Tính tỷ lệ cạnh đúng theo kết quả đối chiếu")
    report_command.add_argument("sample", type=Path)
    report_command.add_argument("verdicts", type=Path)
    args = parser.parse_args()

    try:
        if args.command == "accuracy-report":
            report = accuracy_report(args.sample, args.verdicts)
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0
        if args.command == "accuracy-sample":
            sample = draw_sample(args.edges, args.counts, args.edges_sha256, args.seed)
            print(json.dumps(sample, ensure_ascii=False, indent=2))
            return 0
        if args.command == "collect":
            if args.output.exists():
                raise FileExistsError(args.output)
            plan = cast(Plan, json.loads(args.plan.read_text(encoding="utf-8")))
            result = collect(plan, batch_size=args.batch_size)
            with args.output.open("x", encoding="utf-8") as output:
                output.write(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
            print(args.output)
            return 0

        from neo4j import GraphDatabase, RoutingControl
        from neo4j.exceptions import DriverError, Neo4jError

        from .graph import lookup, lookup_actions, rebuild

        uri = os.environ.get("NEO4J_URI", "bolt://127.0.0.1:7687")
        database = os.environ.get("NEO4J_DATABASE", "neo4j")
        password = os.environ.get("NEO4J_PASSWORD")
        auth = (os.environ.get("NEO4J_USER", "neo4j"), password) if password is not None else None
        try:
            with GraphDatabase.driver(uri, auth=auth) as driver:
                if args.command == "rebuild":
                    print(rebuild(driver, database, args.collection, args.review))
                    return 0
                if args.command in {"graph-counts", "graph-edges"}:
                    query_path = Path(__file__).with_name(args.command.replace("-", "_") + ".cypher")
                    query = query_path.read_text(encoding="utf-8")
                    if args.command == "graph-edges":
                        with driver.session(database=database, default_access_mode="READ", fetch_size=500) as session:
                            edge_result = session.run(query, snapshot=args.snapshot)
                            separator = "["
                            for record in edge_result:
                                print(separator, end="\n")
                                print(json.dumps(record.data(), ensure_ascii=False), end="")
                                separator = ","
                            print("[]" if separator == "[" else "\n]")
                    else:
                        query_result = driver.execute_query(
                            query, snapshot=args.snapshot, database_=database, routing_=RoutingControl.READ,
                        )
                        print(json.dumps(query_result.records[0].data(), ensure_ascii=False, indent=2))
                    return 0
                if args.command == "lookup-actions":
                    rows = lookup_actions(
                        driver, database, args.snapshot,
                        person_id=args.person_id, agency_id=args.agency_id, kind=args.kind,
                    )
                else:
                    rows = lookup(driver, database, args.snapshot, args.person_id)
                print(json.dumps(rows, ensure_ascii=False, indent=2))
        except (DriverError, Neo4jError) as error:
            print(error, file=sys.stderr)
            return 1
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        print(f"Không thể xử lý dữ liệu: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
