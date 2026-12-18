"""Grimp runs in the selected Python environment, outside the analyzer process."""
import json
import sys


def main():
    import grimp
    packages = sys.argv[2:]
    sys.path.insert(0, sys.argv[1])
    graph = grimp.build_graph(*packages, cache_dir=None)
    modules = sorted(graph.modules)
    edges = {module: sorted(graph.find_modules_directly_imported_by(module)) for module in modules}
    downstream = {module: sorted(graph.find_upstream_modules(module)) for module in modules}
    paths = []
    cycles = set()
    for source in modules:
        for target in downstream[source]:
            chain = graph.find_shortest_chain(source, target)
            if chain:
                paths.append({'from': source, 'to': target, 'shortest_chain': list(chain)})
            if source in downstream.get(target, []):
                cycles.add(tuple(sorted({source, target})))
    print(json.dumps({'modules': modules, 'direct_imports': edges, 'transitive_dependencies': downstream,
                      'dependency_paths': paths, 'mutually_reachable_pairs': sorted(cycles),
                      'module_count': len(modules), 'direct_import_count': graph.count_imports()}))


if __name__ == '__main__':
    main()
