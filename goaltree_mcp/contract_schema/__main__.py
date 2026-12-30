# SPDX-License-Identifier: Apache-2.0
"""Export the exact role-parameterized contract without starting the MCP server."""
import argparse
import json
from . import goal_schema


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--role', required=True, help='Consumer-selected role label, not an authorization')
    parser.add_argument('--release-enabled', action='store_true', help='Include the optional release schema')
    args = parser.parse_args()
    print(json.dumps(goal_schema(args.role, args.release_enabled), ensure_ascii=False,
                     allow_nan=False, sort_keys=True, separators=(',', ':')))


if __name__ == '__main__':
    main()
