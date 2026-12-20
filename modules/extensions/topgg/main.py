import logging
import random
import threading
import time

from modules.utils import topgg
from modules.utils.logger import format_duration

logger = logging.getLogger('topgg')

RETRY_MIN = 600
RETRY_MAX = 1200


def read_entries():
    entries = []
    try:
        with open('data/extensions/topgg.txt', encoding='utf-8') as handle:
            for line in handle:
                stripped = line.strip()
                if not stripped or stripped.startswith('#'):
                    continue
                parts = stripped.split()
                if len(parts) >= 2 and parts[1].isdigit():
                    entries.append((parts[0], parts[1]))
    except FileNotFoundError:
        return []
    return entries


def vote_target(token, bot_id, index, total):
    outcome, cooldown = topgg.vote(bot_id, token)
    if outcome == 'voted':
        logger.info(f'Voted for bot {bot_id} ({index}/{total}, next in {format_duration(cooldown)})')
        return outcome, cooldown
    if outcome == 'already':
        logger.info(f'Already voted for bot {bot_id} ({index}/{total}, next in {format_duration(cooldown)})')
        return outcome, cooldown
    if outcome == 'unavailable':
        return outcome, 0
    wait = random.randint(RETRY_MIN, RETRY_MAX)
    logger.warning(f'Vote failed for bot {bot_id} ({index}/{total}), retry in {format_duration(wait)}')
    return outcome, wait


def main(stop_event=None):
    stop_event = stop_event or threading.Event()
    entries = read_entries()
    if not entries:
        logger.debug('No accounts configured')
        return
    logger.info(f'Loaded {len(entries)} vote target(s)')
    schedule = [[token, bot_id, 0.0] for token, bot_id in entries]
    cycle = 0
    while not stop_event.is_set():
        cycle += 1
        logger.debug(f'Vote cycle #{cycle}')
        for index, item in enumerate(schedule, 1):
            if stop_event.is_set():
                break
            token, bot_id, next_at = item
            if time.time() < next_at:
                continue
            logger.debug(f'Voting ({index}/{len(entries)}) for bot {bot_id}')
            outcome, delay = vote_target(token, bot_id, index, len(entries))
            if outcome == 'unavailable':
                return
            item[2] = time.time() + delay
        next_due = min(max(1.0, item[2] - time.time()) for item in schedule)
        if stop_event.wait(next_due):
            break


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO, format='%(asctime)s [%(levelname)s] [%(name)s] %(message)s', datefmt='%H:%M:%S')
    event = threading.Event()
    try:
        main(event)
    except KeyboardInterrupt:
        event.set()
