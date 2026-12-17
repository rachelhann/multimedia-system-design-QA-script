import argparse
import os
import csv
import vimeo
from credentials import CLIENT_ID, CLIENT_SECRET, ACCESS_TOKEN
from pymongo import MongoClient
import ffmpeg
from fractions import Fraction
from timecode import Timecode
from openpyxl import Workbook
from openpyxl.drawing.image import Image as XLImage
# step 1 - add option for the Baselight file, Xytech file,video to process, Excel file to output,
# uploading to Vimeo, and the Vimeo CSV to output.

parser = argparse.ArgumentParser(description='THE CRUCIBLE Proj4')

# input files
parser.add_argument('--baselight', required=True, help='Baselight file to read')
parser.add_argument('--xytech', required=True, help='Xytech file to read')
parser.add_argument('--process', required=True, help='Video file to process')

# output files
parser.add_argument('--excel', required=True, help='Excel file to output')
parser.add_argument('--vimeo', action='store_true', help='Upload rendered shot to Vimeo')
parser.add_argument('--csv', required=True, help='Vimeo status CSV to output')

args = parser.parse_args()
print(args) # TEMP

# step 2 - reuse Project 1
# read Xytech file,, get work order number, list of locations.
workOrder = None
xytechLocations = []

with open(args.xytech, 'r') as xytechFile:
    for line in xytechFile:
        line = line.strip()
        if not line:
            continue
        if line.startswith('Xytech Workorder'):
            workOrder = line.replace('Xytech Workorder', '').strip()
        elif line.startswith('/'):
            xytechLocations.append(line)

# read Baselight file: for each line, get the folder and its frame numbers.
with open(args.baselight, 'r') as f:
    file_1 = f.readlines()

baselightRecords = []

for lineSpace in file_1:
    res = lineSpace.split()
    if not res:
        continue
    baselightRecords.append(res)

# step 3 - fill  database (2 collections)
client = MongoClient('mongodb://localhost:27017/')
db = client['proj4']
#  collection 1: baselight - OG Baselight folder + frames (don't swap yet )
baselightDocs = []

for baselightRecord in baselightRecords:
    folder = baselightRecord[0]
    frames = [int(numStr) for numStr in baselightRecord[1:] if numStr.isdigit()]
    baselightDocs.append({'folder': folder, 'frames': frames})

db.baselight.insert_many(baselightDocs)

# collection 2: Xytech - work order + location
xytechDocs = []

for location in xytechLocations:
    xytechDocs.append({'workorder': workOrder, 'location': location})

db.xytech.insert_many(xytechDocs)

# read back out of the populated database, so the rest of the pipeline works
# off the DB instead of the originally-parsed, in-memory lists.
baselightRecords = [(doc['folder'], doc['frames']) for doc in db.baselight.find()]
xytechLocations = [doc['location'] for doc in db.xytech.find()]
workOrder = db.xytech.find_one()['workorder']


def swap_path(baselightFolder, xytechLocations):
    # drop the leading '/baselightfilesystemN' segment, then find the Xytech
    # location whose path contains the remainder (same approach as Project 1).
    parts = baselightFolder.lstrip('/').split('/')
    remainder = '/'.join(parts[1:])
    for location in xytechLocations:
        if remainder in location:
            return location
    return None


# group frames into ranges, using the swapped Xytech location as the output path
def build_ranges(records):
    # records: list of (location, frameNumbers). Groups consecutive frame
    # numbers per location into [location, frameRangeStr, first, last] ranges.
    ranges = []

    for location, frameNumbers in records:
        firstNumber = None
        previousNumber = None

        for tempNumber in frameNumbers:
            # assign firstNumber and previousNumber to temp, start range (25)
            if firstNumber is None:
                firstNumber = tempNumber
                previousNumber = tempNumber
            # continue sequence (26 = 25 + 1, cont)
            elif tempNumber == previousNumber + 1:
                previousNumber = tempNumber
            # sequence break (60 =/= 29 + 1, end)
            else:
                if firstNumber == previousNumber:
                    frameRange = str(firstNumber)
                else:
                    frameRange = str(firstNumber) + '-' + str(previousNumber)
                # save and append range
                ranges.append([location, frameRange, firstNumber, previousNumber])
                # start new range at current number
                firstNumber = tempNumber
                previousNumber = tempNumber

        # flush last range after the loop ends
        if firstNumber is not None:
            if firstNumber == previousNumber:
                frameRange = str(firstNumber)
            else:
                frameRange = str(firstNumber) + '-' + str(previousNumber)
            ranges.append([location, frameRange, firstNumber, previousNumber])

    return ranges


swappedRecords = [(swap_path(folder, xytechLocations), frames) for folder, frames in baselightRecords]
finalRecords = build_ranges(swappedRecords)

# original (unswapped) Baselight path for each Xytech location, for watermarking later
folderByLocation = {swap_path(folder, xytechLocations): folder for folder, frames in baselightRecords}

# step 4 - get video's length
# ffprobe to get the video's frame rate and total number of frames.
videoInfo = ffmpeg.probe(args.process)
videoStream = next(s for s in videoInfo['streams'] if s['codec_type'] == 'video')
fps = float(Fraction(videoStream['r_frame_rate']))

if 'nb_frames' in videoStream:
    totalFrames = int(videoStream['nb_frames'])
else:
    totalFrames = round(float(videoInfo['format']['duration']) * fps)

# step 5 - timecode converter
def frame_to_timecode(frameNumber, fps):
    return str(Timecode(int(fps), frames=frameNumber + 1))

# step 6 - find the marks inside the video
# 4 second handle, in frames
handleFrames = round(4 * fps)

# drop frames past the end of the video
filteredRecords = [(location, [f for f in frames if f <= totalFrames]) for location, frames in swappedRecords]
# re-group the filtered frames into ranges
videoRanges = build_ranges(filteredRecords)

for videoRange in videoRanges:
    location, frameRange, first, last = videoRange
    # pad the range
    padStart = max(0, first - handleFrames)
    padEnd = min(totalFrames, last + handleFrames)
    videoRange.append(padStart)
    videoRange.append(padEnd)
    # convert the padded range to timecode
    videoRange.append(frame_to_timecode(padStart, fps))
    videoRange.append(frame_to_timecode(padEnd, fps))

print('Ranges within video length:', len(videoRanges)) # TEMP - should be 14
print('First video range [location, frameRange, first, last, padStart, padEnd, tcStart, tcEnd]:', videoRanges[0]) # TEMP

# step 7 - make thumbnails (96x74), one per video range, taken at padStart
THUMB_DIR = 'thumbnails'
os.makedirs(THUMB_DIR, exist_ok=True)

for i, videoRange in enumerate(videoRanges):
    location, frameRange, first, last, padStart, padEnd, tcStart, tcEnd = videoRange
    timestamp = padStart / fps
    thumbPath = os.path.join(THUMB_DIR, f'thumb_{i}.png')
    (
        ffmpeg
        .input(args.process, ss=timestamp)
        .output(thumbPath, vframes=1, s='96x74')
        .overwrite_output()
        .run(quiet=True)
    )
    videoRange.append(thumbPath)

print('First thumbnail:', videoRanges[0][-1]) # TEMP

# extra credit - swap the first two thumbnails for provided photos
videoRanges[0][-1] = 'bonus_thumbnails/bonus_1.png'
videoRanges[1][-1] = 'bonus_thumbnails/bonus_2.png'

# step 8 - make XLS file
# only the ranges within video's length: location, padded range, timecode range, and thumbnail.
wb = Workbook()
ws = wb.active
ws.append(['Location', 'Frame Range', 'Timecode Range', 'Thumbnail'])

for location, frameRange, first, last, padStart, padEnd, tcStart, tcEnd, thumbPath in videoRanges:
    ws.append([location, f'{padStart}-{padEnd}', f'{tcStart}-{tcEnd}'])
    rowIdx = ws.max_row
    ws.row_dimensions[rowIdx].height = 56  # ~74px
    img = XLImage(thumbPath)
    img.width = 96
    img.height = 74
    ws.add_image(img, f'D{rowIdx}')

wb.save(args.excel)

# step 9 - render each shot with watermarks
# top = original Baselight path, bottom = new Xytech path
RENDER_DIR = 'renders'
os.makedirs(RENDER_DIR, exist_ok=True)

for i, videoRange in enumerate(videoRanges):
    location, frameRange, first, last, padStart, padEnd, tcStart, tcEnd, thumbPath = videoRange
    originalFolder = folderByLocation[location]
    startTime = padStart / fps
    duration = (padEnd - padStart) / fps
    outPath = os.path.join(RENDER_DIR, f'shot_{i}.mp4')

    vf = (
        f"drawtext=text='{originalFolder}':x=(w-text_w)/2:y=10:fontsize=18:fontcolor=white:box=1:boxcolor=black@0.5,"
        f"drawtext=text='{location}':x=(w-text_w)/2:y=h-text_h-10:fontsize=18:fontcolor=white:box=1:boxcolor=black@0.5"
    )

    (
        ffmpeg
        .input(args.process, ss=startTime, t=duration)
        .output(outPath, vf=vf)
        .overwrite_output()
        .run(quiet=True)
    )
    videoRange.append(outPath)

# step 10 - upload to Vimeo (weekly assignment 11)
if args.vimeo:
    vimeoClient = vimeo.VimeoClient(token=ACCESS_TOKEN, key=CLIENT_ID, secret=CLIENT_SECRET)

    for i, videoRange in enumerate(videoRanges):
        location, frameRange, first, last, padStart, padEnd, tcStart, tcEnd, thumbPath, outPath = videoRange
        videoUri = vimeoClient.upload(outPath, data={
            'name': f'Shot {i}: {location} {frameRange}',
            'description': f'Frame range {frameRange}, padded {padStart}-{padEnd}',
        })
        videoRange.append(videoUri)
        print('Uploaded:', outPath, '->', videoUri) # TEMP

        # extra credit - swap the first two videos' Vimeo thumbnails for provided photos
        if i == 0:
            vimeoClient.upload_picture(videoUri, 'bonus_thumbnails/bonus_1.png', activate=True)
        elif i == 1:
            vimeoClient.upload_picture(videoUri, 'bonus_thumbnails/bonus_2.png', activate=True)

# step 11 - make the vimeo CSV
if args.vimeo:
    with open(args.csv, 'w', newline='') as csvFile:
        writer = csv.writer(csvFile)
        writer.writerow(['Title', 'URI', 'Public link', 'Status'])

        for videoRange in videoRanges:
            videoUri = videoRange[-1]
            info = vimeoClient.get(videoUri + '?fields=name,link,status,uri').json()
            writer.writerow([info['name'], info['uri'], info['link'], info['status']])

    print('Wrote Vimeo CSV:', args.csv) # TEMP
