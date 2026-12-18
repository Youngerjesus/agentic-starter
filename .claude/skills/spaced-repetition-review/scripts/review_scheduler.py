#!/usr/bin/env python3
import os
import sys
import json
import argparse
from datetime import datetime, timedelta

DEFAULT_BASE_DIR = os.path.abspath(
    os.path.join(
        os.path.dirname(__file__),
        "../../../../quant-trading"
    )
)

class ReviewScheduler:
    def __init__(self, base_dir=DEFAULT_BASE_DIR):
        self.base_dir = base_dir
        self.registry_path = os.path.join(self.base_dir, "review_registry.json")
        self._ensure_paths()

    def _ensure_paths(self):
        """Ensure that base_dir and review_registry.json exist, with migration if needed."""
        if not os.path.exists(self.base_dir):
            os.makedirs(self.base_dir, exist_ok=True)

        legacy_registry_path = os.path.join(self.base_dir, "study", "review_registry.json")

        # Migrate legacy registry if it exists and new one does not
        if not os.path.exists(self.registry_path) and os.path.exists(legacy_registry_path):
            try:
                with open(legacy_registry_path, "r", encoding="utf-8") as f:
                    legacy_data = json.load(f)

                # Scan markdown files to match legacy slugs to new relative paths
                md_files = self.scan_markdown_files()
                new_data = {}

                for legacy_slug, item in legacy_data.items():
                    # Legacy slug might have been "tca-slippage-calculation.md"
                    # New slug should be "study/tca-slippage-calculation.md"
                    matched_new_slug = None

                    # Try to find a file ending with the legacy slug
                    for new_slug in md_files:
                        if new_slug == legacy_slug or new_slug.endswith("/" + legacy_slug) or new_slug.endswith("\\" + legacy_slug):
                            matched_new_slug = new_slug
                            break

                    if matched_new_slug:
                        item["slug"] = matched_new_slug
                        new_data[matched_new_slug] = item
                    else:
                        # Fallback if file not found, keep legacy slug
                        new_data[legacy_slug] = item

                with open(self.registry_path, "w", encoding="utf-8") as f:
                    json.dump(new_data, f, indent=2, ensure_ascii=False)

                # Clean up legacy file
                os.remove(legacy_registry_path)
            except Exception as e:
                # If migration fails, write empty registry to avoid crash, but print warning
                print(f"Warning: Legacy registry migration failed: {e}", file=sys.stderr)
                with open(self.registry_path, "w", encoding="utf-8") as f:
                    json.dump({}, f, indent=2, ensure_ascii=False)

        # Initialize empty registry if not exists
        if not os.path.exists(self.registry_path):
            with open(self.registry_path, "w", encoding="utf-8") as f:
                json.dump({}, f, indent=2, ensure_ascii=False)

    def load_registry(self):
        try:
            with open(self.registry_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, FileNotFoundError):
            return {}

    def save_registry(self, registry):
        with open(self.registry_path, "w", encoding="utf-8") as f:
            json.dump(registry, f, indent=2, ensure_ascii=False)

    def scan_markdown_files(self):
        """Recursively scan base_dir for all .md files and return their relative paths."""
        md_files = []
        for root, _, files in os.walk(self.base_dir):
            for file in files:
                if file.endswith(".md"):
                    abs_path = os.path.join(root, file)
                    rel_path = os.path.relpath(abs_path, self.base_dir)
                    md_files.append(rel_path)
        return md_files

    def sync_registry(self, today_str=None):
        """Scan folder, add new markdown files to registry, and remove deleted files."""
        if today_str is None:
            today_str = datetime.today().strftime("%Y-%m-%d")

        md_files = self.scan_markdown_files()
        registry = self.load_registry()

        # Add new files
        changed = False
        for rel_path in md_files:
            if rel_path not in registry:
                registry[rel_path] = {
                    "slug": rel_path,
                    "interval": 1,
                    "ease_factor": 2.5,
                    "consecutive_passes": 0,
                    "next_review_date": today_str,
                    "last_reviewed": None
                }
                changed = True

        # Clean up deleted files from registry
        to_delete = [slug for slug in registry if slug not in md_files]
        if to_delete:
            for slug in to_delete:
                del registry[slug]
            changed = True

        if changed:
            self.save_registry(registry)

        return registry

    def get_due_reviews(self, today_str=None):
        """Retrieve all notes that are due for review (next_review_date <= today)."""
        if today_str is None:
            today_str = datetime.today().strftime("%Y-%m-%d")

        registry = self.sync_registry(today_str)
        today = datetime.strptime(today_str, "%Y-%m-%d")

        due_list = []
        for slug, item in registry.items():
            next_date_str = item.get("next_review_date", today_str)
            try:
                next_date = datetime.strptime(next_date_str, "%Y-%m-%d")
            except ValueError:
                next_date = today

            if next_date <= today:
                due_list.append(item)

        return due_list

    def update_review(self, slug, score=None, result=None, is_pass=False, errors=None, today_str=None):
        """Update review metrics based on 0-10 score and save."""
        if today_str is None:
            today_str = datetime.today().strftime("%Y-%m-%d")

        # If is_pass is True, score is treated as 8
        if is_pass:
            score = 8

        # Backward compatibility for result parameter
        if score is None:
            if result is not None:
                result_lower = result.lower()
                if result_lower == "pass":
                    score = 8
                elif result_lower == "fail":
                    score = 0
                else:
                    raise ValueError("Result must be either 'pass' or 'fail'")
            else:
                raise ValueError("Either score (0-10), result ('pass'/'fail'), or is_pass=True must be provided")

        # Validate score range
        try:
            score = int(score)
        except (ValueError, TypeError):
            raise ValueError("Score must be an integer between 0 and 10")

        if not (0 <= score <= 10):
            raise ValueError("Score must be between 0 and 10")

        registry = self.load_registry()
        if slug not in registry:
            # Sync first
            self.sync_registry(today_str)
            registry = self.load_registry()
            if slug not in registry:
                raise ValueError(f"File not found in quant-trading directory: {slug}")

        item = registry[slug]
        interval = item.get("interval", 1)
        ease_factor = item.get("ease_factor", 2.5)
        consecutive_passes = item.get("consecutive_passes", 0)

        # Apply SM-2 with 0-10 score grading
        if score < 5:
            # Fail
            consecutive_passes = 0
            interval = 1
            ease_factor = max(1.3, ease_factor - 0.2)
        else:
            # Pass
            consecutive_passes += 1
            if consecutive_passes == 1:
                interval = 1
            elif consecutive_passes == 2:
                interval = 6
            else:
                interval = int(interval * ease_factor)

            # Ease factor adjustment based on score (8 is neutral)
            ease_factor = ease_factor + (score - 8) * 0.1
            ease_factor = max(1.3, min(3.0, ease_factor))

        # Calculate next review date
        today_dt = datetime.strptime(today_str, "%Y-%m-%d")
        next_review_dt = today_dt + timedelta(days=interval)

        item["interval"] = interval
        item["ease_factor"] = round(ease_factor, 2)
        item["consecutive_passes"] = consecutive_passes
        item["last_reviewed"] = today_str
        item["next_review_date"] = next_review_dt.strftime("%Y-%m-%d")
        item["last_score"] = score

        # Initialize or fetch review history
        if "review_history" not in item:
            item["review_history"] = []

        history_entry = {
            "date": today_str,
            "score": score,
            "skipped_by_user": is_pass,
            "errors": errors or []
        }
        item["review_history"].append(history_entry)

        registry[slug] = item
        self.save_registry(registry)
        return item

    def generate_dashboard(self, today_str=None):
        """Generate a summary report of the review progress."""
        if today_str is None:
            today_str = datetime.today().strftime("%Y-%m-%d")

        registry = self.sync_registry(today_str)
        due_reviews = self.get_due_reviews(today_str)

        total_notes = len(registry)
        due_count = len(due_reviews)

        completed_today = []
        for slug, item in registry.items():
            if item.get("last_reviewed") == today_str:
                completed_today.append(item)

        completed_count = len(completed_today)
        total_due_today = completed_count + due_count
        completion_rate = (completed_count / total_due_today * 100) if total_due_today > 0 else 0.0

        # Category statistics
        categories = {}
        for slug, item in registry.items():
            parts = slug.replace("\\", "/").split("/")
            category = parts[0] if len(parts) > 1 else "root"

            if category not in categories:
                categories[category] = {
                    "total": 0,
                    "passed": 0,
                    "scores": [],
                    "intervals": [],
                    "ease_factors": []
                }

            stats = categories[category]
            stats["total"] += 1
            if item.get("consecutive_passes", 0) > 0:
                stats["passed"] += 1

            last_score = item.get("last_score")
            if last_score is not None:
                stats["scores"].append(last_score)

            stats["intervals"].append(item.get("interval", 1))
            stats["ease_factors"].append(item.get("ease_factor", 2.5))

        # Collect recent errors
        recent_errors = []
        for slug, item in registry.items():
            for history in item.get("review_history", []):
                errors = history.get("errors", [])
                if errors:
                    recent_errors.append({
                        "slug": slug,
                        "date": history.get("date"),
                        "score": history.get("score"),
                        "errors": errors
                    })
        # Sort recent errors by date desc
        recent_errors.sort(key=lambda x: x["date"], reverse=True)
        recent_errors = recent_errors[:5]

        # Build Dashboard Output
        lines = []
        lines.append("==================================================")
        lines.append("📚 SPACED REPETITION REVIEW DASHBOARD")
        lines.append(f"Date: {today_str}")
        lines.append("==================================================")
        lines.append(f"• Total Registered Notes: {total_notes}")
        lines.append(f"• Today's Reviews: {completed_count} completed / {due_count} remaining")
        lines.append(f"• Daily Completion Rate: {completion_rate:.1f}%")
        lines.append("")

        lines.append("📂 Category Performance Summary:")
        lines.append(f"{'Category':<15} | {'Total':<5} | {'Passed':<6} | {'Avg Score':<9} | {'Avg Interval':<12} | {'Avg Ease':<8}")
        lines.append("-" * 70)
        for cat, stats in categories.items():
            avg_score = sum(stats["scores"]) / len(stats["scores"]) if stats["scores"] else 0.0
            avg_interval = sum(stats["intervals"]) / len(stats["intervals"])
            avg_ease = sum(stats["ease_factors"]) / len(stats["ease_factors"])
            lines.append(f"{cat:<15} | {stats['total']:<5} | {stats['passed']:<6} | {avg_score:<9.1f} | {avg_interval:<12.1f} | {avg_ease:<8.2f}")
        lines.append("")

        lines.append("⚠️ Recent Omissions / Concept Gaps:")
        if recent_errors:
            for err in recent_errors:
                err_str = ", ".join(err["errors"])
                lines.append(f"• [{err['date']}] {err['slug']} (Score: {err['score']})")
                lines.append(f"  └─ Gaps: {err_str}")
        else:
            lines.append("• No recorded errors or concept gaps!")
        lines.append("==================================================")

        return "\n".join(lines)

def main():
    parser = argparse.ArgumentParser(description="Spaced Repetition SM-2 Scheduler for quant-trading Notes")
    parser.add_argument("--study-dir", dest="base_dir", default=DEFAULT_BASE_DIR, help="Path to quant-trading base directory")
    parser.add_argument("--scan", action="store_true", help="Scan files, sync registry, and print due list")
    parser.add_argument("--update", action="store_true", help="Update a review result")
    parser.add_argument("--slug", help="Relative path of the markdown file")
    parser.add_argument("--score", type=int, help="Review score (0-10)")
    parser.add_argument("--result", choices=["pass", "fail"], help="Legacy result (pass/fail)")
    parser.add_argument("--pass", dest="is_pass", action="store_true", help="Skip the review with a pass (metacognitive skip)")
    parser.add_argument("--error", action="append", dest="errors", help="Error/omission message for review history logging")
    parser.add_argument("--dashboard", action="store_true", help="Print study review statistics dashboard")
    parser.add_argument("--date", help="Custom base date (YYYY-MM-DD), defaults to today")

    args = parser.parse_args()
    scheduler = ReviewScheduler(args.base_dir)

    base_date = args.date
    if not base_date:
        base_date = datetime.today().strftime("%Y-%m-%d")

    if args.scan:
        scheduler.sync_registry(base_date)
        due = scheduler.get_due_reviews(base_date)
        print(json.dumps(due, indent=2, ensure_ascii=False))

    elif args.dashboard:
        dashboard_txt = scheduler.generate_dashboard(base_date)
        print(dashboard_txt)

    elif args.update:
        if not args.slug:
            parser.error("--slug is required for update")
        if args.score is None and args.result is None and not args.is_pass:
            parser.error("Either --score, --result, or --pass is required for update")
        try:
            updated_item = scheduler.update_review(
                args.slug,
                score=args.score,
                result=args.result,
                is_pass=args.is_pass,
                errors=args.errors,
                today_str=base_date
            )
            print(json.dumps(updated_item, indent=2, ensure_ascii=False))
        except Exception as e:
            print(f"Error: {e}", file=sys.stderr)
            sys.exit(1)
    else:
        parser.print_help()

if __name__ == "__main__":
    main()
