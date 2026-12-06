#!/usr/bin/env python3
from __future__ import annotations
import argparse, os, sys, time
from pathlib import Path

PROJECT_ROOT=Path(__file__).resolve().parents[3]
if str(PROJECT_ROOT) not in sys.path: sys.path.insert(0,str(PROJECT_ROOT))
for raw in (PROJECT_ROOT/'projects'/'infra'/'.env').read_text(encoding='utf-8').splitlines():
    if raw.strip() and not raw.lstrip().startswith('#') and '=' in raw:
        key,value=raw.split('=',1); os.environ.setdefault(key.strip(),value.strip().strip('"').strip("'"))

from projects.seller_workspace.core.database import DATABASE
from projects.seller_workspace.services.ebay.taxonomy.client import EbayTaxonomyClient
from projects.seller_workspace.services.ebay.taxonomy.reference_export import export_category_pack,export_taxonomy_reference,has_complete_aspect_reference,import_bulk_category_aspects,store_complete_tree
from projects.seller_workspace.services.ebay.taxonomy.repository import TaxonomyRepository
from projects.seller_workspace.services.ebay.taxonomy.repository import CategoryTreeMetadata
from projects.seller_workspace.services.ebay.taxonomy.resolver import LazyTaxonomyResolver
from projects.seller_workspace.services.ebay.rest_client import EbayRestApiError

def main():
    p=argparse.ArgumentParser(); p.add_argument('marketplace'); p.add_argument('--output-dir',type=Path)
    p.add_argument('--sync-tree',action='store_true'); p.add_argument('--force-tree',action='store_true')
    p.add_argument('--sync-aspects',action='store_true')
    p.add_argument('--force-aspects',action='store_true'); p.add_argument('--category-id'); p.add_argument('--old-category-id')
    a=p.parse_args(); market=a.marketplace.upper(); client=EbayTaxonomyClient(); repo=TaxonomyRepository(DATABASE)
    if a.sync_tree:
        meta=client.get_default_tree(market)
        tree_id=str(meta['categoryTreeId']); version=str(meta['categoryTreeVersion'])
        current=repo.get_tree_metadata(market)
        if (not a.force_tree and current and current.category_tree_id==tree_id and current.category_tree_version==version
                and repo.has_complete_tree(market,version)):
            repo.save_tree_metadata(CategoryTreeMetadata(market,tree_id,version,int(time.time())))
            print(f'arbre version={version} inchange; telechargement complet evite')
        else:
            payload=client.get_category_tree(tree_id)
            version,count=store_complete_tree(market,payload); print(f'arbre synchronise version={version} categories={count}')
    if a.sync_aspects:
        if has_complete_aspect_reference(market) and not a.force_aspects:
            print('aspects deja complets pour la version courante; aucun appel eBay')
        else:
            metadata=repo.get_tree_metadata(market)
            if metadata is None: p.error('synchroniser d abord l arbre avec --sync-tree')
            import tempfile
            try:
                with tempfile.TemporaryDirectory(prefix='ebay-taxonomy-download-') as temporary:
                    download=Path(temporary)/f'{market}-{metadata.category_tree_version}.json.gz'
                    size=client.download_item_aspects(metadata.category_tree_id,download)
                    result=import_bulk_category_aspects(market,download)
                    print(f'aspects synchronises categories={result["categories"]} aspects={result["aspects"]} octets={size}')
            except EbayRestApiError as exc:
                print(f'avertissement: import massif indisponible chez eBay; cache local preserve: {exc}',file=sys.stderr)
    base=a.output_dir or PROJECT_ROOT/'projects'/'seller_workspace'/'exports'/'ebay-taxonomy-reference'/market
    if a.category_id:
        LazyTaxonomyResolver(repo,client).get_or_refresh_category_aspects(market,a.category_id)
        print(export_category_pack(market,a.category_id,base/'category-packs',old_category_id=a.old_category_id))
    else:
        print(export_taxonomy_reference(market,base))
    return 0
if __name__=='__main__': raise SystemExit(main())
