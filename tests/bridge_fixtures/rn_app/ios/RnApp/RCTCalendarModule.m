#import "RCTCalendarModule.h"

@implementation RCTCalendarModule

RCT_EXPORT_MODULE(CalendarModule);

RCT_EXPORT_METHOD(createEvent:(NSString *)name location:(NSString *)location)
{
  [self persistEvent:name];
}

- (void)persistEvent:(NSString *)name
{
  NSLog(@"create %@ at %@", name, @"");
}

@end
