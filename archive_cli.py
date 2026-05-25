#!/usr/bin/env python3
"""
Email Archiving CLI - Command-line interface for running workflows
"""

import argparse
import sys
from pathlib import Path

from workflows import list_workflows, get_workflow, WORKFLOWS
from email_processor import EmailProcessor, process_workflow
from utils import remove_from_downloaded


def cmd_list_workflows(args):
    """List all available workflows"""
    print("\n📋 Available Workflows:\n")
    for name, workflow in WORKFLOWS.items():
        print(f"  • {name}")
        print(f"    {workflow.description}")
        print(f"    → {workflow.base_dir}")
        print()


def cmd_run_workflow(args):
    """Run a specific workflow"""
    try:
        workflow = get_workflow(args.workflow)

        # Validate --title for named_release workflows
        if workflow.collection_type == "named_release" and not args.title:
            print(f"❌ Workflow '{args.workflow}' requires --title")
            sys.exit(1)

        # Validate --path for non-IMAP sources
        source = args.source or "imap"
        if source != "imap" and not args.path:
            print(f"❌ --source {source} requires --path")
            sys.exit(1)

        # Non-IMAP sources are stubbed
        if source != "imap":
            print(f"❌ Source '{source}' is not yet implemented")
            sys.exit(1)

        process_workflow(
            args.workflow,
            force=args.force,
            title=args.title,
            message_id=args.message_id,
        )
    except ValueError as e:
        print(f"❌ {e}")
        sys.exit(1)


def cmd_show_workflow(args):
    """Show detailed workflow configuration"""
    try:
        workflow = get_workflow(args.workflow)
        print(f"\n📄 Workflow: {workflow.name}")
        print(f"Description: {workflow.description}")
        print(f"\n📂 Storage:")
        print(f"  Base Dir: {workflow.base_dir}")
        print(f"  Folder Pattern: {workflow.folder_pattern}")
        print(f"\n📧 Email Criteria:")
        print(f"  Sender: {workflow.sender or 'Any'}")
        print(f"  Subject: {workflow.subject_filter or 'Any'}")
        print(f"  Folder: {workflow.imap_folder}")
        if workflow.before_date:
            print(f"  Before: {workflow.before_date}")
        if workflow.after_date:
            print(f"  After: {workflow.after_date}")
        print(f"\n🔧 Processing:")
        print(f"  Release Pattern: {workflow.release_number_pattern}")
        print(f"  Normalize Audio: {workflow.normalize_audio}")
        print(f"  Merge Fragments: {workflow.merge_fragments}")
        print(f"\n⚙️  Attachment Processors:")
        for proc in workflow.attachment_processors:
            print(f"  • {proc.name}")
            print(f"    Patterns: {', '.join(proc.file_patterns)}")
            print(f"    Handler: {proc.handler}")
            if proc.options:
                print(f"    Options: {proc.options}")
        print()
    except ValueError as e:
        print(f"❌ {e}")
        sys.exit(1)


def cmd_process_single(args):
    """Process a single email by UID or Message-ID"""
    try:
        workflow = get_workflow(args.workflow)
        processor = EmailProcessor(workflow)

        # Fetch specific email
        from imap_utils import fetch_emails
        imap_args = workflow.to_imap_args()

        if args.uid:
            imap_args["uid"] = args.uid
        elif args.message_id:
            imap_args["message_id"] = args.message_id
        else:
            print("❌ Must specify either --uid or --message-id")
            sys.exit(1)

        found = False
        for msg in fetch_emails(imap_args):
            processor.process_single_email(
                msg,
                force=args.force,
                title=args.title,
                override_number=args.volume,
            )
            found = True
            break

        if not found:
            print("❌ Email not found")
            sys.exit(1)

    except ValueError as e:
        print(f"❌ {e}")
        sys.exit(1)


def cmd_check_status(args):
    """Check status of processed emails for a workflow"""
    try:
        workflow = get_workflow(args.workflow)
        base_dir = Path(workflow.base_dir)

        if not base_dir.exists():
            print(f"❌ Directory does not exist: {base_dir}")
            sys.exit(1)

        # Discover folders based on collection type
        if workflow.collection_type == "bound_volume":
            # Look for Issue_N or Volume_N folders
            prefix = workflow.release_indicator + "_"
            folders = sorted([
                d for d in base_dir.iterdir()
                if d.is_dir() and d.name.startswith(prefix)
            ])
        elif workflow.collection_type == "playlist":
            # Single folder — the playlist itself
            playlist_dir = base_dir / workflow.single_release_name
            folders = [playlist_dir] if playlist_dir.exists() else []
        elif workflow.collection_type == "named_release":
            # Every subdirectory is a named release
            folders = sorted([d for d in base_dir.iterdir() if d.is_dir()])
        else:
            folders = []

        print(f"\n📊 Status for {workflow.name} ({workflow.collection_type}):")
        print(f"Base: {base_dir}\n")
        print(f"{'Folder':<30} {'raw.json':<12} {'Audio Files':<12} {'Status'}")
        print("-" * 75)

        for folder in folders:
            raw_json = folder / "raw.json"
            audio_dir = folder / "audio"

            has_json = "✅" if raw_json.exists() else "❌"

            if audio_dir.exists():
                audio_files = list(audio_dir.glob("*.mp3")) + list(audio_dir.glob("*.m4a"))
                audio_count = len(audio_files)
            else:
                audio_count = 0

            status = "Complete" if raw_json.exists() and audio_count > 0 else "Incomplete"

            print(f"{folder.name:<30} {has_json:<12} {audio_count:<12} {status}")

        if not folders:
            print("  (no releases found)")

        print()

    except ValueError as e:
        print(f"❌ {e}")
        sys.exit(1)


def cmd_remove_uid(args):
    """Remove a UID from the processed registry"""
    try:
        workflow = get_workflow(args.workflow)
        registry_path = Path(workflow.base_dir) / workflow.registry_filename
        
        if remove_from_downloaded(args.uid, str(registry_path)):
            print(f"✅ Removed UID {args.uid} from {workflow.name} registry")
        else:
            print(f"⚠️  UID {args.uid} not found in {workflow.name} registry")
            
    except ValueError as e:
        print(f"❌ {e}")
        sys.exit(1)


def cmd_process_list(args):
    """Process a list of Message-IDs from a file"""
    try:
        workflow = get_workflow(args.workflow)
    except ValueError as e:
        print(f"❌ {e}")
        sys.exit(1)

    # Validate --title for named_release workflows
    if workflow.collection_type == "named_release" and not args.title:
        print(f"❌ Workflow '{args.workflow}' requires --title")
        sys.exit(1)

    # Read Message-IDs from file
    list_path = Path(args.list_file)
    if not list_path.exists():
        print(f"❌ File not found: {list_path}")
        sys.exit(1)

    with open(list_path, 'r') as f:
        message_ids = [line.strip() for line in f if line.strip()]

    print(f"📋 Found {len(message_ids)} Message-IDs in {list_path.name}")

    # Process each Message-ID
    from imap_utils import fetch_emails

    for i, msg_id in enumerate(message_ids, 1):
        print(f"\n[{i}/{len(message_ids)}] Processing: {msg_id[:60]}...")

        try:
            processor = EmailProcessor(workflow)
            imap_args = workflow.to_imap_args()
            imap_args["message_id"] = msg_id

            found = False
            for msg in fetch_emails(imap_args):
                processor.process_single_email(msg, force=args.force, title=args.title)
                found = True
                break

            if not found:
                print(f"  ⚠️  Email not found")

        except Exception as e:
            print(f"  ❌ Error: {e}")

    print(f"\n✅ Done — processed {len(message_ids)} Message-IDs")


def main():
    parser = argparse.ArgumentParser(
        description="Email Archiving System - Process emails with configurable workflows"
    )
    
    subparsers = parser.add_subparsers(dest="command", help="Available commands")
    
    # List workflows
    list_parser = subparsers.add_parser("list", help="List all available workflows")
    list_parser.set_defaults(func=cmd_list_workflows)
    
    # Show workflow details
    show_parser = subparsers.add_parser("show", help="Show workflow configuration")
    show_parser.add_argument("workflow", help="Workflow name")
    show_parser.set_defaults(func=cmd_show_workflow)
    
    # Run workflow
    run_parser = subparsers.add_parser("run", help="Run a workflow")
    run_parser.add_argument("workflow", help="Workflow name")
    run_parser.add_argument("--force", action="store_true", help="Reprocess existing emails")
    run_parser.add_argument("--source", choices=["imap", "filesystem", "dropbox", "google_drive"],
                            help="Ingestion source (default: imap)")
    run_parser.add_argument("--path", help="Source path (required for non-IMAP sources)")
    run_parser.add_argument("--title", help="Release title (required for nice_threads)")
    run_parser.add_argument("--message-id", dest="message_id", help="Filter by Message-ID")
    run_parser.set_defaults(func=cmd_run_workflow)
    
    # Process single email
    single_parser = subparsers.add_parser("process-one", help="Process a single email")
    single_parser.add_argument("workflow", help="Workflow name")
    single_parser.add_argument("--uid", help="Email UID")
    single_parser.add_argument("--message-id", dest="message_id", help="Email Message-ID")
    single_parser.add_argument("--force", action="store_true", help="Reprocess if exists")
    single_parser.add_argument("--source", choices=["imap", "filesystem", "dropbox", "google_drive"],
                               help="Ingestion source (default: imap)")
    single_parser.add_argument("--path", help="Source path (required for non-IMAP sources)")
    single_parser.add_argument("--title", help="Release title (required for nice_threads)")
    single_parser.add_argument("--volume", help="Explicitly set the volume/issue number (appends if folder already exists)")
    single_parser.set_defaults(func=cmd_process_single)
    
    # Check status
    status_parser = subparsers.add_parser("status", help="Check processing status")
    status_parser.add_argument("workflow", help="Workflow name")
    status_parser.set_defaults(func=cmd_check_status)
    
    # Remove UID from processed list
    remove_parser = subparsers.add_parser("remove-uid", help="Remove UID from processed registry")
    remove_parser.add_argument("workflow", help="Workflow name")
    remove_parser.add_argument("uid", help="Email UID to remove")
    remove_parser.set_defaults(func=cmd_remove_uid)

    # Process list of Message-IDs
    list_parser = subparsers.add_parser("process-list", help="Process a list of Message-IDs from a file")
    list_parser.add_argument("workflow", help="Workflow name")
    list_parser.add_argument("list_file", help="File containing Message-IDs (one per line)")
    list_parser.add_argument("--force", action="store_true", help="Reprocess if exists")
    list_parser.add_argument("--title", help="Release title (required for named_release)")
    list_parser.set_defaults(func=cmd_process_list)
    
    args = parser.parse_args()
    
    if not args.command:
        parser.print_help()
        sys.exit(1)
    
    args.func(args)


if __name__ == "__main__":
    main()
